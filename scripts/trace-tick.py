#!/usr/bin/env python3
"""Trace the GDScript a tick or frame reaches, through script and gs-sim's Rust, in a directory of checkouts.

    python3 -I scripts/trace-tick.py <repos dir> <out dir> [--cold FILE] [--repos FILE] [--only repo,repo]

<repos dir> holds one directory per repository (links are fine), gs-sim among them; it is only read. Takes a few
minutes. Writes <out dir>/tick-trace.tsv, which gen-tick-functions.py turns into the gate's lists:
  category a   runs every tick or frame (kind tick), is a job spread over frames (background) or answers an input
           b   runs on an event something in the tick finds: a shot, a hit, a death, a changed map
  reached_from is the path back to the root. HUDs, hooks, load time and menu code are not written.

Markers in the code are never read: only the code itself, and the cold list, say what is hot. The cold list
(default gs-sim's ci/trace-cold.tsv, kept there because it describes gs-sim's own code) has one edge a line:
  from<TAB>to<TAB>evidence     file.gd::function, file.gd::Inner.function, rust dir/file.rs::function; from may be *
An edge belongs there when its caller's own guard shows that the call is not per tick, frame, player, bot, shot
or snapshot: read the caller, name the guard. Work that is hot is ported, never listed. It excuses one edge, not
the function: a second hot caller still shows it. <out dir>/cold-used.tsv lists the edges that were needed; take
the others out. After a change to a listed caller, read the guard again: a cut edge stays cut.
--repos (default gs-sim's ci/trace-repos.tsv): kind<TAB>name<TAB>repo. `module`: a Rust module only that
repository uses (`x_*` is a prefix); `game`: a project to trace besides game-* and mg-*; `pack`: one to load with
the addons.

Limits: static, by name where a type is unknown. Not seen: names built at run time, and Rust functions passed as
values. A call matched by name alone counts as real until the cold list says otherwise.
"""
import argparse
import collections, multiprocessing, os, re, sys

_args = argparse.ArgumentParser(usage=__doc__)
_args.add_argument('repos_dir'); _args.add_argument('out_dir')
_args.add_argument('--cold'); _args.add_argument('--repos'); _args.add_argument('--only')
ARGS = _args.parse_args()
SRC = ARGS.repos_dir.rstrip('/')
OUT = ARGS.out_dir
SKIP_DIRS = {'tests', 'test', 'examples', 'example', 'tools', 'editor', 'qa', 'vendor', 'target', 'ci', 'fixtures', '.godot', 'godot-sqlite'}
SKIP_FILE = re.compile(r'(_selftest|_test|_tests|_bench|_checks?|_probe_run)\.gd$')
KW = set('if elif else for while match return var await and or not in func print assert preload load range int float str bool abs min max self super true false null pass'.split())
FRAME_SIG = re.compile(r'^(process_frame|physics_frame|frame_pre_draw|frame_post_draw)$')
ROOTS = {'_process', '_physics_process', '_input', '_unhandled_input', '_unhandled_key_input', '_shortcut_input', '_gui_input', '_draw',
         '_integrate_forces', '_process_modification', '_process_modification_with_delta'}
CONTROLS = re.compile(r'^(Control|CanvasLayer|Label|RichTextLabel|Button|.*Container|Panel|TextureRect|ColorRect|ProgressBar|TextureProgressBar|LineEdit|TextEdit|CodeEdit|Tree|ItemList|Popup\w*|Window|.*Dialog|.*Button|H?V?Slider|Range|SpinBox|TabBar|NinePatchRect|GraphEdit|MenuBar|EditorPlugin|EditorScript)$')
UIPATH = re.compile(r'(?:^|[/_])(?:hud|huds|menu|menus|ui|scoreboard|scoreboards|console|browser|crosshair|killfeed|radar|minimap|nameplate|name_tag|name_tags|workbench|map_edit|editor|edit|settings_screen|touch)(?=[_./])')
LOADNAME = re.compile(r'^(_ready|_init|_enter_tree|_exit_tree|_notification|_static_init|_to_string|_?setup\w*|_?configure\w*|_?register\w*|\w*prewarm\w*|_?warm\w*|_?load\w*|_?build\w*|_?rebuild\w*|_?bake\w*|_?import\w*|_?install\w*|_?parse\w*|_?generate\w*|change_map|change_to_map|change_to_next|change_game|_do_change|_change_mode|_on_map_\w+|_enter_level|shutdown|scan|_?wear\w*|_?dress\w*|attach_async|_attach_async|to_scene_async|draw_world_async|add_player|remove_player|add_bot|remove_bot|_?fetch\w*|_?download\w*|_?mount\w*|apply_dictionary|make_\w+|_make_\w+|create\w*|_create\w*|_?on_setting\w*|_?on_cvar\w*|_?retier\w*|restart|_?open_\w+|_?close_\w+)$')
EVENTNAME = re.compile(r'^(_?on_\w+|_?handle\w*|_?receive\w*|_?recv\w*|_?(srv|cl|rpc|sv)_\w+|_?hear\w*|_?(fire|fired|shoot|hit|hurt|damage|apply_damage|take_damage|deal|kill|killed|die|died|explode|detonate|throw|respawn|spawn|drop|pick_?up|equip|unequip|reload|award|join|leave|kick|announce|broadcast|punish|heal|revive|burst|ignite|give|grant|score|swap|switch|begin_round|start_round|end_round|play_(shot|hit|impact|sound|eject|death|remote|at)|swing|stab|melee|penetrate|ricochet|shatter|smash|break)(_\w+)?)$')
TICKISH = re.compile(r'(?:^|_)(tick|ticks|ticked|frame|frames|step|steps|stepped|process|processed|physics|update|updated|advance|advanced|present|presented|simulate|simulated|sync|synced|delta|snapshot|drawn|each|all)(?:_|$)')
BUILTIN = set('size append append_array has get set call emit connect disconnect is_connected is_empty clear erase keys values duplicate find sort sort_custom push_back pop_back pop_front push_front insert remove_at resize fill slice filter map reduce any all join split begins_with ends_with length substr replace format count get_node get_node_or_null has_method call_deferred callv bind unbind bindv is_valid get_object get_method new queue_free free add_child remove_child get_parent get_tree get_children normalized length_squared distance_to distance_squared_to dot cross lerp rotated is_zero_approx min max front back merge get_or_add has_all reverse hash strip_edges to_lower to_upper get_instance_id set_meta get_meta has_meta has_signal emit_signal notification set_process set_physics_process rpc rpc_id play stop is_playing seek abs floor ceil round clamp assign intersect_ray intersect_shape show hide look_at to_local to_global translate is_inside_tree create_tween instantiate get_collider set_stream is_queued_for_deletion get_script set_deferred is_stopped start set_trans set_ease set_parallel tween_property tween_callback tween_interval close open flush contains left right get_slice to_int to_float trim_prefix trim_suffix rstrip lstrip pad_zeros pad_decimals containsn rfind is_valid_int num xform looking_at'.split())
UTIL = set('x String HashingContext FileAccess DirAccess Crypto Time JSON RegEx RegExMatch Image Marshalls OS Engine Input ZIPReader ZIPPacker HTTPClient StreamPeerBuffer PacketPeerUDP TCPServer StreamPeerTCP XMLParser ConfigFile Tween PropertyTweener RandomNumberGenerator Mutex Thread Semaphore SurfaceTool MeshDataTool AStar3D PhysicsServer3D RenderingServer AudioServer DisplayServer'.split())
GENERIC = set('Node Node3D Node2D Object RefCounted Variant Resource CharacterBody3D Control Callable Array Dictionary'.split())


def split_args(s):
    out = []; d = 0; cur = ''; q = None
    for ch in s:
        if q:
            cur += ch
            if ch == q: q = None
            continue
        if ch in '"\'': q = ch
        if ch in '([{': d += 1
        if ch in ')]}':
            d -= 1
            if d < 0: break
        if ch == ',' and d == 0: out.append(cur); cur = ''; continue
        cur += ch
    if cur.strip(): out.append(cur)
    return out


def strip_comment(line):
    q = None; i = 0
    while i < len(line):
        c = line[i]
        if q:
            if c == '\\': i += 2; continue
            if c == q: q = None
        elif c == '#': return line[:i].rstrip()
        elif c in '"\'': q = c
        i += 1
    return line.rstrip()


class Fn:
    def __init__(s, cls, name, line, static, indent):
        s.cls = cls; s.name = name; s.line = line; s.static = static; s.indent = indent
        s.lines = []; s.params = {}; s.ret = None; s.need = 0; s.doc = ''; s.marker = ''; s.dead = 0; s.total = 0; s.siglines = 1
        s.id = (cls.id, name)


class Cls:
    def __init__(s, id, path):
        s.id = id; s.path = path; s.name = None; s.extends = None; s.members = {}; s.consts = {}; s.funcs = {}
        s.signals = {}; s.parent = None; s.base = None


def doc_above(raw, n):
    i = n - 2; out = []
    while i >= 0 and raw[i].lstrip().startswith(('#', '@')):
        out.append(raw[i].strip()); i -= 1
    out = out[::-1]
    mk = ' '.join(x for x in out if re.search(r'native-twin:|hot-script:', x))
    text = ' '.join(x.lstrip('# ') for x in out if x.startswith('#') and not re.search(r'native-twin:|hot-script:|@warning', x))
    return text, mk


def parse_file(path, rel, classes):
    raw = open(path, encoding='utf-8', errors='replace').read().split('\n')
    root = Cls(rel, rel); classes[rel] = root
    logical = []; buf = None; depth = 0; tri = False
    for n, l in enumerate(raw, 1):
        if tri or l.count('"""') % 2:
            tri = tri ^ bool(l.count('"""') % 2); continue
        t = strip_comment(l)
        bare = re.sub(r'"(\\.|[^"\\])*"|\'(\\.|[^\'\\])*\'', '""', t)
        d = sum(bare.count(c) for c in '([{') - sum(bare.count(c) for c in ')]}')
        ind = len(l) - len(l.lstrip('\t '))
        if buf is None:
            if not t.strip(): continue
            buf = [n, ind, t.strip(), 1]; depth = d
        elif t.strip():
            buf[3] += 1; buf[2] += ' ' + t.strip(); depth += d
        if depth <= 0 and not buf[2].endswith('\\'):
            logical.append(buf); buf = None; depth = 0
        elif buf[2].endswith('\\'): buf[2] = buf[2][:-1].rstrip()
    if buf: logical.append(buf)
    stack = [(-1, root)]; cur = None; acc = None
    for n, ind, t, nl in logical:
        if cur is not None and ind > cur.indent:
            cur.lines.append((n, ind, t, nl)); continue
        cur = None
        while ind <= stack[-1][0]: stack.pop()
        c = stack[-1][1]
        t = re.sub(r'^@tool\s+', '', t)
        m = re.match(r'(?:@\w+(?:\([^)]*\))?\s+)*(static\s+)?func\s+(\w+)\s*\((.*)\)\s*(?:->\s*([\w.\[\], ]+?))?\s*:(.*)$', t)
        if m:
            # the first ")" that closes the parameters, when a lambda or call follows on the line
            f = Fn(c, m.group(2), n, bool(m.group(1)), ind)
            for p in split_args(m.group(3)):
                pm = re.match(r'\s*(\w+)\s*(?::\s*([\w.\[\]]+))?', p)
                if pm:
                    f.params[pm.group(1)] = pm.group(2)
                    if '=' not in p: f.need += 1
            f.ret = m.group(4); f.siglines = nl
            f.doc, f.marker = doc_above(raw, n)
            f.marker += ' ' + (re.search(r'#.*$', raw[n - 1]).group(0) if '# native-twin' in raw[n - 1] or '# hot-script' in raw[n - 1] else '')
            if m.group(5).strip(): f.lines.append((n, ind + 1, m.group(5).strip(), 0))
            c.funcs[f.name] = f; cur = f; continue
        if acc and ind > acc[1]:
            m = re.match(r'(get|set)\s*(?:\(\s*(\w*)[^)]*\))?\s*:\s*(.*)$', t)
            if m:
                f = Fn(acc[0], '@%s.%s' % (acc[2], m.group(1)), n, False, ind)
                if m.group(2): f.params[m.group(2)] = None
                if m.group(3): f.lines.append((n, ind + 1, m.group(3), 0))
                acc[0].funcs[f.name] = f; cur = f
            continue
        acc = None
        m = re.match(r'class\s+(\w+)(?:\s+extends\s+([\w."/:]+))?\s*:', t)
        if m:
            k = Cls(rel + '::' + m.group(1), rel); k.name = m.group(1); k.extends = m.group(2) and m.group(2).rstrip(':'); k.parent = c; classes[k.id] = k
            c.consts[m.group(1)] = ('inner', k.id); stack.append((ind, k)); continue
        m = re.match(r'class_name\s+(\w+)(?:\s+extends\s+([\w."/:]+))?', t)
        if m:
            c.name = m.group(1)
            if m.group(2): c.extends = m.group(2)
            continue
        m = re.match(r'extends\s+([\w."/:\-]+)', t)
        if m: c.extends = m.group(1); continue
        m = re.match(r'signal\s+(\w+)', t)
        if m: c.signals[m.group(1)] = n; continue
        m = re.match(r'(?:@\w+(?:\([^)]*\))?\s+)*(?:static\s+)?(var|const)\s+(\w+)\s*(?::(?!=)\s*([\w.\[\], ]+?))?\s*(?::?=\s*(.*?))?(:)?$', t)
        if m:
            name, typ, val = m.group(2), m.group(3), m.group(4) or ''
            if m.group(1) == 'const':
                pm = re.match(r'(?:preload|load)\(\s*"([^"]+)"', val)
                c.consts[name] = ('preload', pm.group(1)) if pm else ('val', val)
            c.members[name] = (typ and typ.strip(), val)
            if m.group(5): acc = (c, ind, name)


# ---------------------------------------------------------------- Rust
INNER = re.compile(r'Stock::inner\(\s*"(?:[^"/]*/)*([^"/]+\.gd)"\s*,\s*"\w+"\s*,')
ALLSTAT = []
# comments blanked, a raw string made a plain one and a quote character dropped, in one pass: a `//` or a quote inside another token must not end it
LEX = re.compile(r'''//[^\n]*|/\*.*?\*/|\bb?r(\#*)"(.*?)"\1|"(?:\\.|[^"\\])*"|'(?:\\(?:x\w\w|u\{\w+\}|.)|[^'\\\n])\'''', re.S)
def lex(m):
    s = m.group(0)
    if s[:2] in ('//', '/*'): return re.sub(r'[^\n]', ' ', s)
    if s[0] == "'": return "'_'"
    if s[0] != '"': return '"' + re.sub(r'[\\"]', '_', m.group(2)) + '"'
    return s


def load_rust():
    base = SRC + '/gs-sim/rust/crates'
    fns = []; byfile = collections.defaultdict(lambda: collections.defaultdict(list)); byname = collections.defaultdict(list)
    ids = {}; uses = {}; globs = {}
    for dp, dn, fl in os.walk(base):
        dn[:] = [d for d in dn if d not in ('tests', 'benches', 'examples', 'target', 'vendor')]
        for f in sorted(fl):
            if not f.endswith('.rs') or f in ('tests.rs', 'test.rs'): continue
            p = os.path.join(dp, f); rel = os.path.relpath(p, base)
            src = open(p, errors='replace').read()
            src = LEX.sub(lex, src)
            src = re.split(r'#\[cfg\(test\)\]\s*mod ', src)[0]
            fieldname = dict(re.findall(r'\b(\w+)\s*:\s*(?:StringName::from|sname|sn|n)\(\s*"(\w+)"', src))
            for nm in re.finditer(r'names!\s*[({]([^;]*)', src): fieldname.update(re.findall(r'\b(\w+)\s*=\s*"(\w+)"', nm.group(1)))
            strs = []
            def keep(m): strs.append(m.group(0)[1:-1]); return '"%d"' % (len(strs) - 1)
            src = re.sub(r'"(?:\\.|[^"\\])*"', keep, src)
            src = re.sub(r"'(\\.|[^'\\])'", "'_'", src)
            full_ = re.sub(r'"(\d+)"', lambda mm: '"' + strs[int(mm.group(1))] + '"', src); full_ = INNER.sub(r'Stock::new("\1",', full_); stat = []
            for mm in re.finditer(r'static\s+(\w+)\s*:\s*[\w:]*Stock\s*=\s*[\w:]*Stock::new\(\s*"([^"]+)"\s*,\s*&?(\[.*?\]|\w+)', full_, re.S):
                ns = mm.group(3)
                if ns[0] != '[':
                    k = re.search(r'\b' + ns + r'\b[^=;]*=\s*&?\[(.*?)\]', full_, re.S); ns = k.group(1) if k else ''
                stat.append((mm.group(1), mm.group(2), set(re.findall(r'"(\w+)"', ns))))
            ALLSTAT.extend(stat)
            opens = []; pair = {}
            for j in re.finditer(r'[{}]', src):
                if j.group() == '{': opens.append(j.start())
                elif opens: pair[opens.pop()] = j.start()
            impls = [(m.end() - 1, pair.get(m.end() - 1, len(src)), m.group(2), m.group(1)) for m in
                     re.finditer(r'\bimpl(?:<[^>]*>)?\s+(?:([\w:]+)(?:<[^>]*>)?\s+for\s+)?(\w+)[^{;]*\{', src)]
            for m in re.finditer(r'\bfn\s+(\w+)', src):
                d = 0; j = m.end()
                while j < len(src):
                    c = src[j]
                    if c in '([': d += 1
                    elif c in ')]': d -= 1
                    elif c in '{;' and d == 0: break
                    j += 1
                if j >= len(src) or src[j] == ';': continue
                body = re.sub(r'"(\d+)"', lambda mm: '"' + strs[int(mm.group(1))] + '"', src[j:pair.get(j, len(src)) + 1])
                im = tr = None
                for a, b, n, t in impls:
                    if a < m.start() < b: im, tr = n, t
                pre = src[max(0, m.start() - 160):m.start()]
                fm = re.search(r'#\[func(?:\(([^\]]*)\))?\](?:\s*#\[[^\]]*\])*\s*(?:pub(?:\([^)]*\))?\s+)?$', pre)
                rn = re.search(r'rename\s*=\s*(\w+)', fm.group(1) or '') if fm else None
                fn = dict(name=m.group(1), file=rel, impl=im, trait=tr, func=bool(fm), gname=rn.group(1) if rn else m.group(1),
                          line=src.count('\n', 0, m.start()) + 1, body=body, nid=len(fns), np=len([a for a in split_args(src[src.find('(', m.end()) + 1:j]) if a.strip() and not re.match(r'\s*&?\s*(mut\s+)?self\b', a) and ':' in a.split('->')[0]]))
                # calls into script: (method, receiver hint, arg count or None)
                script = set(); emits = set(); bare = 0
                def sym(x):
                    x = x.strip()
                    q = re.match(r'&?\s*(?:StringName::from\(\s*)?"(\w+)"', x)
                    if q: return q.group(1)
                    q = re.match(r'&?\s*(?:[\w:]+(?:\(\))?\.)*(\w+)(?:\.clone\(\))?$', x)
                    return ('?' if not q else fieldname.get(q.group(1), q.group(1)))
                for mm in re.finditer(r'(?:([\w]+)(?:\(\))?\s*)?\.\s*(call|call_deferred|try_call|callv|emit_signal|call_static)\s*\(', body):
                    args = split_args(body[mm.end():mm.end() + 1500])
                    if not args: continue
                    kind = mm.group(2)
                    if kind == 'call_static':
                        if len(args) > 1: script.add((sym(args[1]), sym(args[0]).lower(), None))
                        continue
                    first = args[0].strip()
                    if len(args) == 1 and kind != 'callv': bare += 1; continue
                    if kind == 'callv' and len(args) == 1: bare += 1; continue
                    nm = sym(first)
                    if nm in ('emit_signal', 'emit'):
                        q = re.search(r'"(\w+)"', args[1]); 
                        if q: emits.add((q.group(1), mm.group(1) or ''))
                        continue
                    al = args[1].strip()
                    nargs = 0 if al in ('&[]',) else (len(split_args(al[2:-1])) if al.startswith('&[') and al.endswith(']') else (1 if al.startswith('std::slice::from_ref') else None))
                    if kind == 'emit_signal': emits.add((nm, mm.group(1) or ''))
                    elif nm == '?': bare += 1
                    else: script.add((nm, mm.group(1) or '', nargs))
                for mm in re.finditer(r'signals\(\)\s*\.\s*(\w+)\(\)\s*\.\s*emit', body): emits.add((mm.group(1), 'self'))
                # helper fns that take a name: call(&obj, "name", ..), ask(obj, &k.name)
                for mm in re.finditer(r'(?<![\w.])(call\w*|ask\w*|invoke\w*|tell\w*|run_script|method)\s*\(\s*&?(?:mut\s+)?([\w.]+)[^,;()]*(?:\([^()]*\))?\s*,\s*(&?[\w."]+)', body):
                    nm = sym(mm.group(3))
                    if mm.group(3).startswith('"') or '&' in mm.group(3): script.add((nm, mm.group(2).split('.')[-1], None))
                fn['script'] = script; fn['emits'] = emits; fn['bare'] = bare
                fn['stocked'] = {nm: fs for nm, fs in ((nm, {sf for id_, sf, ns in stat if nm in ns and re.search(r'\b' + id_ + r'\b', body)}) for nm, _, _ in script) if fs}
                here = {id_ for id_, _, _ in stat}; fn['stat'] = {w for w in re.findall(r'\b([A-Z][A-Z_0-9]+)\s*(?:\(\))?\.(?:own|extends|stock|is)\w*\(', body)} - here
                fn['cbs'] = set(re.findall(r'(?:callable|from_object_method)\s*\((?:[^"();]*,)?\s*"(\w+)"', body))
                fn['framecb'] = bool(re.search(r'connect\w*\(\s*"(process_frame|physics_frame|frame_pre_draw|frame_post_draw)"', body))
                fn['rootfn'] = bool(tr and re.match(r'(?:\w+::)*I[A-Z]', tr) and m.group(1) in ('process', 'physics_process', 'input', 'unhandled_input', 'integrate_forces', 'draw', 'process_modification', 'process_modification_with_delta', 'gui_input'))
                fns.append(fn); byfile[rel][fn['name']].append(fn); byname[fn['name']].append(fn)
            ids[rel] = set(re.findall(r'\b[A-Z]\w+', src))
            us = ' '.join(re.findall(r'\buse\s+([^;]+);', src)); uses[rel] = set(re.findall(r'\b[a-z_]\w*', us)); globs[rel] = '*' in us
    PATHED.clear()
    common = set('new len get set push iter from into call map clone insert clear is_empty contains next default drop bind bind_mut field step tick run update apply take read write add start stop end'.split())
    for fn in fns:
        out = set(); crate = fn['file'].split('/')[0]; moddir = os.path.dirname(fn['file'])
        for mm in re.finditer(r'((?:\w+::)*)(\.?)\b([a-z_]\w*)\s*(?:::<[^>]*>)?\(', fn['body']):
            path, dot, n = mm.group(1), mm.group(2), mm.group(3)
            if n not in byname: continue
            selfcall = dot and re.search(r'\bself$', fn['body'][max(0, mm.start() - 5):mm.start()])
            if n in common and not (selfcall or path) and (dot or n not in byfile[fn['file']]):
                if dot:  # everyday name: only when one type this file names has it with this many arguments
                    na = len(split_args(fn['body'][mm.end():mm.end() + 1500])); bound = 'bind' in fn['body'][max(0, mm.start() - 40):mm.start()]
                    c = [g for g in byname[n] if g['impl'] in ids[fn['file']] and g['np'] == na]
                    if len(c) == 1 and (bound or na >= 2): out.add(c[0]['nid'])
                continue
            cand = []
            if path:
                mod = path.rstrip(':').split('::')[-1]
                if mod == 'Self': mod = fn['impl']
                cand = [g for g in byname[n] if g['impl'] == mod or re.search(r'(?:^|/)%s(?:/mod)?\.rs$' % re.escape(mod or '#'), g['file'])]
                same = [g for g in cand if g['file'].split('/')[0] == crate]; cand = same or cand
                segm = [q for q in path.rstrip(':').split('::') if q not in ('crate', 'super', 'self', 'Self')]
                full = [g for g in cand if len(segm) > 1 and re.search(r'(?:^|/)%s(?:/mod)?\.rs$' % '/'.join(map(re.escape, segm)), g['file'])]
                if full: cand = full
                elif path.startswith('crate::') and len(segm) == 1:  # a module of the crate's root
                    top = [g for g in cand if re.search(r'/src/%s(?:/mod)?\.rs$' % re.escape(segm[0]), g['file'])]; cand = top or cand
                else: near = [g for g in cand if os.path.dirname(g['file']).startswith(moddir)]; cand = near or cand
                if len(cand) > 4:  # several files of that name: the one under this file's own module, or under the path's first module
                    own = fn['file'][:-3].removesuffix('/mod').removesuffix('/lib') + '/'
                    kin = [g for g in cand if g['file'].startswith(own)] or [g for g in cand if segm and '/' + segm[0] + '/' in g['file']]
                    if 0 < len(kin) <= 4: cand = kin
                if len(cand) > 4: cand = []
            if not cand: cand = byfile[fn['file']].get(n, [])
            if selfcall and cand:
                own = [g for g in cand if g['impl'] == fn['impl']]; cand = own or cand
            if not cand and len(byname[n]) == 1 and (dot or path or n in uses[fn['file']] or globs[fn['file']]): cand = byname[n]
            if not cand and dot:  # a method of a type this file names
                cand = [g for g in byname[n] if g['impl'] in ids[fn['file']] and g['file'].split('/')[0] == crate]
                if len(cand) > 4: cand = []
            out.update(g['nid'] for g in cand)
            if path or not dot: PATHED.update((fn['nid'], g['nid']) for g in cand)
        fn['calls'] = out
    for fn in fns:
        fn.pop('body')
        for nm, _, _ in fn['script']:  # a Stock another file declares
            fs = {sf for id_, sf, ns in ALLSTAT if id_ in fn['stat'] and nm in ns}
            if fs and nm not in fn['stocked']: fn['stocked'][nm] = fs; fn.setdefault('xst', set()).add(nm)
    return fns


CUTS = collections.defaultdict(set); WILD = set()
def load_cuts(p):
    for l in open(p):
        c = l.rstrip('\n').split('\t')
        if l[:1] == '#' or len(c) < 3: continue
        c = [re.sub(r'(\.gd::\w+)::(?=\w+$)', r'\1.', x) for x in c[:2]]; CUTS[c[0]].add(c[1])
def rid(f): return 'rust ' + os.path.basename(f['file']) + '::' + f['name']
def rid2(f): return 'rust ' + '/'.join(f['file'].split('/')[-2:]) + '::' + f['name']
def gid(x): f, _, c = x[0].partition('::'); return os.path.basename(f) + '::' + (c.replace('::', '.') + '.' if c else '') + x[1]
def hit(x, y):
    if (x, y, y) not in WILD: WILD.add((x, y, y)); open(OUT + '/cold-used.tsv', 'a').write('%s\t%s\t%s\n' % (x, y, y))
def cut(a, b):
    for x in a:
        t = CUTS.get(x)
        if t:
            for y in b:
                if y in t: hit(x, y); return True
                if not y.startswith('rust '):
                    for w in ('*', '@' + y.split('::')[-1]):
                        if w in t:
                            if (x, w, y) not in WILD: WILD.add((x, w, y)); open(OUT + '/cold-used.tsv', 'a').write('%s\t%s\t%s\n' % (x, w, y))
                            return True
    return any(y in CUTS['*'] and not hit('*', y) for y in b) if '*' in CUTS else False


# ---- a game's own Rust port is entered from shared Rust through a test on that game's own script, so in any other game the entry is a no-op
OWNERS = {}; PREFIX = {}; SUBOWN = {}; EXTRA = {'game': [], 'pack': []}
def load_repos(p):
    for l in open(p):
        c = l.rstrip('\n').split('\t')
        if l[:1] == '#' or len(c) < 2: continue
        if c[0] != 'module': EXTRA[c[0]].append(c[1])
        elif c[1].endswith('*'): PREFIX[c[1][:-1]] = c[2]
        elif '/' in c[1]: SUBOWN[c[1]] = c[2]
        else: OWNERS[c[1]] = c[2]
ENTRY = re.compile(r'^(dispatch|incoming|arrival|ensure_game_ticked|server_tick|client_tick|module_tick|player_update|player_listens|ready|applied|interpolated|predict|pull|event|props|bind_\w+|run|think|turn|tick|tick_once|timers|server|client|update|tell|listens|ensure|admit|drive|process|before|after|ask_\w+|callback|due|aim_sent|covered|watching|roaming|hauled|hauling|transition|pose|press_swing|move_player|begin_finale)$')
def rowner(x):
    o = x.get('own')
    if o is None:
        p = x['file'].split('/src/', 1)[-1] if x['file'].startswith('gs-sim-gdext/') else ''; d = p.split('/')[0].removesuffix('.rs')
        o = OWNERS.get(d) or next((v for k, v in PREFIX.items() if d.startswith(k)), '') or next((v for k, v in SUBOWN.items() if p.startswith((k + '/', k + '.rs'))), '')
        x['own'] = o
    return o
UNI = ''
PATHED = set(); HELP = set()
def load_helpers(fns):
    """Functions of one game's port that another game's port calls by path, with what they call there."""
    st = [b for a, b in PATHED if rowner(fns[a]) and rowner(fns[b]) and rowner(fns[a]) != rowner(fns[b])]
    while st:
        x = st.pop()
        if x in HELP: continue
        HELP.add(x); st += [y for y in fns[x]['calls'] if rowner(fns[y]) == rowner(fns[x])]
def alien(x, to):
    """A name match between one game's Rust port and another game's own script."""
    h = rowner(x); g = to[0].split('/', 1)[0]
    return bool(h and g != h and re.match(r'(game|mg)-', g) and '/addons/' not in to[0] and x['nid'] not in HELP)
def foreign(x, y):
    """Shared Rust entering another game's port by one of its entry points."""
    h = rowner(y)
    return bool(h and h != UNI and not rowner(x) and ENTRY.match(y['name']))


def rust_closure(fns, start, par=None):
    seen = {start}; st = [start]; script = set(); emits = set(); bare = 0
    par = {} if par is None else par
    while st:
        x = fns[st.pop()]
        script |= {(a, b, c, x['nid']) for a, b, c in x['script']}; emits |= {(a, b, x['nid']) for a, b in x['emits']}; bare += x['bare']
        for y in x['calls']:
            if y not in seen and not foreign(x, fns[y]) and not cut((rid(x), rid2(x)), (rid(fns[y]), rid2(fns[y]))): seen.add(y); par[y] = x['nid']; st.append(y)
    return script, emits, seen


def segs(expr):
    out = []; i = 0; n = len(expr)
    while i < n:
        m = re.compile(r'[$%]?\w+').match(expr, i)
        if not m: break
        name = m.group(0); i = m.end(); call = None; idx = 0
        while i < n and expr[i] in '([':
            d = 0; j = i
            while j < n:
                if expr[j] in '([{': d += 1
                elif expr[j] in ')]}':
                    d -= 1
                    if d == 0: break
                j += 1
            if expr[i] == '(': call = expr[i + 1:j]
            else: idx += 1
            i = j + 1
        out.append((name, call, idx))
        if i < n and expr[i] == '.': i += 1
        else: break
    return out


def receiver_before(text, pos):
    i = pos - 1
    while i >= 0:
        c = text[i]
        if c in ')]':
            d = 0
            while i >= 0:
                if text[i] in ')]}': d += 1
                elif text[i] in '([{':
                    d -= 1
                    if d == 0: break
                i -= 1
            i -= 1; continue
        if c.isalnum() or c in '_.$%': i -= 1; continue
        if c == '"': i = text.rfind('"', 0, i) - 1; continue
        break
    return text[i + 1:pos]


class Universe:
    """One game with the addons it links (or every addon together)."""
    def __init__(s, name, classes, repos, rust):
        s.name = name
        s.c = {k: v for k, v in classes.items() if k.split('/', 1)[0] in repos}
        s.addon = {}
        for k in s.c:
            m = re.match(r'([^/]+)/addons/([^/]+)/', k)
            if m: s.addon[m.group(2)] = m.group(1)
        s.byname_c = {}
        for k in s.c.values():
            if k.name and not k.parent and (k.name not in s.byname_c or k.id.startswith(name + '/')): s.byname_c[k.name] = k
        for k in s.c.values(): k.base = s.base_of(k)
        s.kids = collections.defaultdict(list)
        for k in s.c.values():
            if k.base: s.kids[k.base.id].append(k)
        s.defs = collections.defaultdict(list)
        for k in s.c.values():
            for n, f in k.funcs.items(): s.defs[n].append(f)
        s._named = {}; s._anc = {}; s._desc = {}; s._tv = {}; s._mem = {}
        s.fns = [f for k in s.c.values() for f in k.funcs.values()]
        s.rf = rust
        s.rbyimpl = collections.defaultdict(dict); s.rfuncs = collections.defaultdict(list)
        for x in rust:
            if x['func']: s.rbyimpl[x['impl']][x['gname']] = x; s.rfuncs[x['gname']].append(x)
        s.accessors = collections.defaultdict(list)
        for f in s.fns:
            if f.name[0] == '@': s.accessors[f.name[1:].split('.')[0]].append(f)
        s.sigdecl = collections.defaultdict(list)
        for k in s.c.values():
            for n in k.signals: s.sigdecl[n].append(k)
        s.edges = collections.defaultdict(list); s.dyn = collections.defaultdict(list); s.ambig = collections.defaultdict(list)
        s.conns = collections.defaultdict(list); s.reg = collections.defaultdict(set); s.links = collections.defaultdict(set)
        s.emits = []; s.natcalls = collections.defaultdict(set); s.native_reached = collections.defaultdict(set)
        s.framecbs = []; s.nat_frame = []
        s._rc = {}
        s.registry(); s.connections()
        for f in s.fns: s.analyze(f)

    # ---- classes
    def res(s, path, frm):
        if path.startswith('uid:'): return None
        if path.startswith('res://'):
            p = path[6:]
            m = re.match(r'addons/([^/]+)/', p)
            if m: return s.c.get('%s/%s' % (s.addon.get(m.group(1)), p))
            return s.c.get(frm.id.split('/', 1)[0] + '/' + p) or s.c.get(s.name + '/' + p)
        return s.c.get(os.path.normpath(os.path.join(os.path.dirname(frm.path), path)))
    def base_of(s, k):
        e = k.extends
        if not e: return None
        if e.startswith('"'): p = s.res(e.split('"')[1], k)
        elif '.' in e:
            a, b = e.split('.', 1); q = s.byname_c.get(a) or s.lookup_const(k, a); p = s.c.get(q.path + '::' + b) if q else None
        else: p = s.byname_c.get(e) or s.lookup_const(k, e)
        return None if p is k else p
    def lookup_const(s, k, name):
        x = k; n = 0
        while x and n < 40:
            v = x.consts.get(name)
            if v:
                if v[0] == 'preload': return s.res(v[1], x)
                if v[0] == 'inner': return s.c.get(v[1])
                if re.match(r'\w+$', v[1]) and v[1] != name: return s.byname_c.get(v[1])
            x = getattr(x, 'base', None) or x.parent; n += 1
    def cls_of(s, k, name):
        if not name: return None
        p = name.split('.'); c = s.lookup_const(k, p[0]) or s.byname_c.get(p[0])
        for n in p[1:]:
            if not c: return None
            c = s.lookup_const(c, n)
        return c
    def anc(s, k):
        r = s._anc.get(k.id)
        if r is None:
            r = []; x = k
            while x and x not in r and len(r) < 40: r.append(x); x = x.base
            s._anc[k.id] = r
        return r
    def desc(s, k):
        r = s._desc.get(k.id)
        if r is None:
            r = []; st = list(s.kids[k.id]); seen = {k.id}
            while st:
                x = st.pop()
                if x.id in seen: continue
                seen.add(x.id); r.append(x); st += s.kids[x.id]
            s._desc[k.id] = r
        return r
    def engine_base(s, k):
        e = s.anc(k)[-1].extends
        return (RBASE.get(e) or e) if e and e[0] != '"' else ''
    def methods(s, k, name, superonly=False):
        out = []
        for a in s.anc(k)[1 if superonly else 0:]:
            if name in a.funcs: out.append(a.funcs[name]); break
        if not superonly: out += [d.funcs[name] for d in s.desc(k) if name in d.funcs]
        return out
    def member(s, k, name):
        key = (k.id, name)
        if key in s._mem: return s._mem[key]
        r = None
        for a in s.anc(k):
            if name in a.members: r = (a, a.members[name]); break
        if not r:
            for d in s.desc(k):
                if name in d.members: r = (d, d.members[name]); break
        if not r and k.parent: r = s.member(k.parent, name)
        s._mem[key] = r
        return r

    # ---- types
    def t_name(s, k, t):
        if not t: return None
        m = re.match(r'Array\[([\w.]+)\]$', t) or re.match(r'Dictionary\[[\w.]+,\s*([\w.]+)\]$', t)
        if m: return ('arr', s.t_name(k, m.group(1)))
        c = s.cls_of(k, t)
        if c: return ('cls', c)
        if t.startswith('GSSim') and t != 'GSSim': return ('native', t)
        if t in ('Variant', 'Object', 'RefCounted', 'Node', 'Node3D', 'Resource', 'Array', 'Dictionary', 'Callable'): return None
        return ('engine', t)
    def t_val(s, k, f, val, depth):
        if not val or depth > 6: return None
        val = val.strip()
        m = re.search(r'(?:ClassDB\.instantiate|GSSim\.\w+|GSNativeHooks\.\w+|\w*[Nn]ative\w*\.(?:make|create|of|shared|instance))\(\s*(?:&?"(\w+)"|([\w.]+))', val)
        if m:
            n = m.group(1); mem = s.member(k, m.group(2)) if m.group(2) else None
            if mem:
                q = re.search(r'"(GSSim\w+)"', mem[1][1] or ''); n = q and q.group(1)
            if n and n.startswith('GSSim'): return ('native', n)
            if not n and re.search(r'ClassDB\.instantiate|GSNativeHooks|GSSim\.', val): return ('native', None)
        m = re.search(r'\bas\s+([\w.]+)$', val)
        if m: return s.t_name(k, m.group(1))
        if val[0] in '"\'': return ('engine', 'String')
        if re.match(r'[\d\-\[{&]', val) or val.startswith(('Vector', 'Packed', 'Transform', 'Basis', 'Color', 'Time.', 'maxi', 'mini', 'maxf', 'minf')): return ('engine', 'x')
        sg = segs(val)
        if not sg: return None
        if re.search(r'[)\w\]]\s+(?:if|and|or|==|!=|\+|-|<|>)', val): 
            if ' if ' not in val: return None
            val = val.split(' if ')[0]; sg = segs(val)
        return s.t_chain(k, f, sg, depth + 1)
    def t_var(s, k, f, name, depth):
        key = (k.id, f.name if f else None, name)
        if key in s._tv: return s._tv[key]
        s._tv[key] = None
        r = s._tv[key] = s._t_var(k, f, name, depth)
        return r
    def _t_var(s, k, f, name, depth):
        if name == 'self': return ('cls', k)
        if f is not None:
            if name in f.params: return s.t_name(k, f.params[name])
            for n, ind, t, _ in f.lines:
                if name not in t: continue
                m = re.match(r'var\s+' + name + r'\b\s*(?::(?!=)\s*([\w.\[\], ]+?))?\s*(?::?=\s*(.*))?$', t)
                if m:
                    if m.group(1):
                        r = s.t_name(k, m.group(1))
                        if r: return r
                    return s.t_val(k, f, m.group(2), depth + 1)
                m = re.match(r'for\s+' + name + r'\b\s*(?::\s*([\w.]+))?\s+in\s+(.*?):', t)
                if m:
                    if m.group(1): return s.t_name(k, m.group(1))
                    it = s.t_val(k, f, m.group(2), depth + 1)
                    return it[1] if it and it[0] == 'arr' else None
        mem = s.member(k, name)
        if mem:
            owner, (typ, val) = mem
            r = s.t_name(owner, typ) if typ else None
            if not r and val and val != 'null': r = s.t_val(owner, None, val, depth + 1)
            if r: return r
            if depth < 3:
                pat = re.compile(r'(?:self\.)?' + name + r'\s*=\s*(.+)$')
                for a in [owner] + s.desc(owner):
                    for fn in a.funcs.values():
                        for n, ind, t, _ in fn.lines:
                            if not t.startswith((name, 'self.')): continue
                            m = pat.match(t)
                            if m and m.group(1) != 'null':
                                r = s.t_val(a, fn, m.group(1), depth + 2)
                                if r: return r
            return None
        c = s.cls_of(k, name)
        if c: return ('static', c)
        if name.startswith('GSSim') and name != 'GSSim': return ('native', name)
        if name[:1].isupper(): return ('engine', name)
        return None
    def t_chain(s, k, f, sg, depth=0):
        if depth > 7 or not sg: return None
        name, call, idx = sg[0]
        if name == 'preload':
            m = re.match(r'\s*"([^"]+)"', call or ''); c = s.res(m.group(1), k) if m else None; t = ('static', c) if c else None
        elif call is not None:
            ms = s.methods(k, name); t = s.t_name(ms[0].cls, ms[0].ret) if ms else None
        else: t = s.t_var(k, f, name, depth)
        for i in range(idx): t = t[1] if t and t[0] == 'arr' else None
        for name, call, idx in sg[1:]:
            if t is None: return None
            if name == 'new' and t[0] == 'static': t = ('cls', t[1])
            elif t[0] in ('cls', 'static'):
                c = t[1]
                if call is not None:
                    ms = s.methods(c, name); t = s.t_name(ms[0].cls, ms[0].ret) if ms else None
                else:
                    mem = s.member(c, name)
                    if mem: t = s.t_var(mem[0], None, name, depth + 1)
                    else:
                        cc = s.lookup_const(c, name); t = ('static', cc) if cc else None
            elif t[0] == 'arr' and name in ('get', 'back', 'front', 'pop_back', 'pop_front', 'values', 'pick_random'): t = t if name == 'values' else t[1]
            elif t[0] == 'native' and name == 'new': pass
            elif t[0] == 'engine' and (name == 'new' or t[1] in UTIL): t = ('engine', t[1])
            else: t = None
            for i in range(idx): t = t[1] if t and t[0] == 'arr' else None
        return t

    # ---- references to functions (a function named without a call)
    def refs(s, f, text, start=0):
        out = []; k = f.cls
        for m in re.finditer(r'(?<![\w$%"])([A-Za-z_]\w*)', text[start:]):
            n = m.group(1); p = start + m.start(); e = start + m.end()
            if n in KW or n not in s.defs: continue
            if text[:p].count('"') % 2: continue
            rest = text[e:].lstrip()
            if re.search(r'(?:is_connected|disconnect)\([^()]*$', text[:p]): continue
            if rest.startswith('(') or (rest.startswith('=') and not rest.startswith('==')) or rest.startswith(':='): continue
            if p > 0 and text[p - 1] == '.':
                t = s.t_chain(k, f, segs(receiver_before(text, p - 1)))
                if t and t[0] in ('cls', 'static') and not s.member(t[1], n): out += s.methods(t[1], n)
            else:
                if n in f.params or s.member(k, n) or any(re.match(r'(var|for)\s+' + n + r'\b', l[2]) for l in f.lines): continue
                out += s.methods(k, n)
        for m in re.finditer(r'Callable\(\s*([\w.]+)\s*,\s*&?"(\w+)"', text[start:]):
            t = s.t_chain(k, f, segs(m.group(1)))
            if t and t[0] in ('cls', 'static'): out += s.methods(t[1], m.group(2))
            elif not (t and t[0] == 'native'): out += s.pick(s.defs.get(m.group(2), []), m.group(1).split('.')[-1], None) or []
        return out
    def nat_refs(s, f, text):
        out = []
        for m in re.finditer(r'Callable\(\s*([\w.]+)\s*,\s*&?"(\w+)"', text):
            t = s.t_chain(f.cls, f, segs(m.group(1)))
            c = s.native_fn(t[1] if t and t[0] == 'native' else None, m.group(2))
            if c and (not t or t[0] == 'native'): out += c
        return out

    # ---- callable storage: key ('m', owner id, member) or ('v', function id, local)
    def slot(s, f, expr):
        sg = segs(expr)
        if not sg: return None
        last = sg[-1][0]
        if last in ('get', 'values', 'keys', 'back', 'front', 'pop_back', 'pop_front', 'append', 'bind', 'duplicate') and len(sg) > 1: sg = sg[:-1]; last = sg[-1][0]
        if len(sg) == 1:
            if last in f.params: return ('v', f.id, last)
            mem = s.member(f.cls, last)
            if mem and not any(re.match(r'(var|for)\s+' + last + r'\b', l[2]) for l in f.lines): return ('m', mem[0].id, last)
            return ('v', f.id, last)
        t = s.t_chain(f.cls, f, sg[:-1])
        if t and t[0] in ('cls', 'static'):
            mem = s.member(t[1], last)
            if mem: return ('m', mem[0].id, last)
        return ('?', '', last)
    def registry(s):
        def feed(f, slot, rhs):
            if not slot: return
            tg = s.refs(f, rhs)
            if re.search(r'\bfunc\s*\(', rhs): tg += [x for c, i in s.calls_in(f, rhs, quiet=True) for x in c]
            s.reg[slot].update(x.id for x in tg)
            for x in s.nat_refs(f, rhs): s.reg[slot].add(('native', x['nid']))
            m = re.match(r'^([\w.]+(?:\[[^\]]*\]|\.(?:get|bind|back|front)\(.*\))?)$', rhs.strip())
            if m and not re.match(r'[\d.]+$|true|false|null', rhs.strip()):
                src = s.slot(f, m.group(1))
                if src and src != slot: s.links[slot].add(src)
        s.owners = collections.defaultdict(set); s.msgs = set()
        callable_like = re.compile(r'\b_?\w+\b')
        for k in s.c.values():
            for n, (t, v) in k.members.items():
                s.owners[n].add(k.id)
                if v and any(w in s.defs for w in callable_like.findall(v)):
                    ff = Fn(k, '@init', 0, False, 0); feed(ff, ('m', k.id, n), v)
        for f in s.fns:
            for n, ind, t, _ in f.lines:
                m = re.match(r'(?:var\s+)?([\w.]+(?:\[[^\]]*\])?)\s*(?::\s*[\w.\[\]]+\s*)?:?=(?!=)\s*(.+)$', t)
                if m: feed(f, s.slot(f, m.group(1)), m.group(2))
                m = re.match(r'for\s+(\w+)\b.*?\bin\s+(.*?):', t)
                if m:
                    a = s.slot(f, m.group(2))
                    if a: s.links[('v', f.id, m.group(1))].add(a)
                m = re.search(r'\bmessages\.on\(\s*[^,]+,\s*(.+)\)', t)
                if m: s.msgs.update(x.id for x in s.refs(f, m.group(1)))
                for m in re.finditer(r'([\w.]+)\.(?:append|push_back|get_or_add)\((.*)\)', t): feed(f, s.slot(f, m.group(1)), m.group(2))
                # callables handed to a function: its parameter holds them
                for m in re.finditer(r'(?<![\w$%])([A-Za-z_]\w*)\s*\(', t):
                    nme = m.group(1)
                    if nme in BUILTIN or nme not in s.defs: continue
                    args = split_args(t[m.end():])
                    if not any(re.search(r'\bfunc\s*\(|Callable\(', a) or (re.match(r'\s*[\w.]+(\.bind\(.*\))?\s*$', a) and re.search(r'\b_?[a-z]\w*', a)) for a in args): continue
                    p = m.start()
                    if p and t[p - 1] == '.':
                        tt = s.t_chain(f.cls, f, segs(receiver_before(t, p - 1))); ms = s.methods(tt[1], nme) if tt and tt[0] in ('cls', 'static') else (s.defs[nme] if len(s.defs[nme]) == 1 and not tt else [])
                    else: ms = s.methods(f.cls, nme)
                    for g in ms:
                        for a, pn in zip(args, g.params):
                            if g.params[pn] in (None, 'Callable', 'Variant', 'Array', 'Dictionary'): feed(f, ('v', g.id, pn), a)
        changed = True; n = 0
        while changed and n < 12:
            changed = False; n += 1
            for d, ss in s.links.items():
                cur = s.reg[d]; b = len(cur)
                for x in ss: cur |= s.held(x) if x in s.reg or x[0] == '?' else set()
                if len(cur) != b: changed = True
    def held(s, slot):
        if not slot: return set()
        if slot[0] == '?':
            ow = [o for o in s.owners.get(slot[2], ()) if s.reg.get(('m', o, slot[2]))]
            return set().union(*(s.reg[('m', o, slot[2])] for o in ow)) if len(ow) == 1 else set()
        return s.reg.get(slot, set())

    # ---- signals
    def connections(s):
        for f in s.fns:
            for n, ind, t, _ in f.lines:
                if 'connect(' not in t: continue
                for m in re.finditer(r'(?<!dis)(?<!is_)\bconnect\(', t):
                    p = m.start(); args = split_args(t[m.end():])
                    if not args or re.search(r'dis$|is_$', t[:p]): continue
                    rcv = receiver_before(t, p - 1) if p and t[p - 1] == '.' else ''
                    am = re.match(r'\s*&?"(\w+)"', args[0])
                    if am and len(args) > 1: sig = am.group(1); own = rcv; h = args[1]
                    else:
                        sg = segs(rcv)
                        if not sg: continue
                        sig = sg[-1][0]; own = rcv[:rcv.rfind('.')] if '.' in rcv else ''; h = args[0]
                    tt = s.t_chain(f.cls, f, segs(own)) if own else ('cls', f.cls)
                    st = tt[1] if tt and tt[0] in ('cls', 'static') else None
                    if tt and tt[0] in ('engine', 'native') and tt[1] not in GENERIC: st = 'engine:' + str(tt[1])
                    tg = [x.id for x in s.refs(f, h)]; nat = [x['nid'] for x in s.nat_refs(f, h)]; lam = bool(re.match(r'\s*func\b', h))
                    lamt = [x.id for c, i in s.calls_in(f, h, quiet=True) for x in c] if lam else []
                    if not tg and not nat and not lam:
                        hs = s.held(s.slot(f, h.strip())) if re.match(r'\s*[\w.]+(\.bind\(.*)?$', h) else set()
                        tg = [x for x in hs if x[0] != 'native']; nat = [x[1] for x in hs if x[0] == 'native']
                    c = dict(sig=sig, st=st, tg=tg, nat=nat, lam=lam, lamt=lamt, at='%s:%d' % (f.cls.path, n), h=h.strip()[:60], fn=f.id)
                    s.conns[sig].append(c)
                    if FRAME_SIG.match(sig) and 'ONE_SHOT' not in t:
                        s.framecbs += [(x, sig, c['at']) for x in tg + lamt]; s.nat_frame += [(x, sig, c['at']) for x in nat]
                        if lam: s.framecbs.append((f.id, sig + ' lambda', c['at']))
    def sig_connections(s, sig, emitter):
        """(matching connections, connections of the same name whose sender is unknown)"""
        hit = []; maybe = []
        fam = {c.id for c in s.anc(emitter)} | {c.id for c in s.desc(emitter)} if emitter else set()
        few = len({s.anc(k)[-1].id for k in s.sigdecl.get(sig, ())}) <= 1
        for c in s.conns.get(sig, ()):
            if isinstance(c['st'], str): continue
            if c['st'] is None or emitter is None: (hit if few else maybe).append(c)
            elif c['st'].id in fam: hit.append(c)
        return hit, maybe

    # ---- untyped names
    def pick(s, ds, hint, nargs):
        if nargs is not None: ds = [d for d in ds if d.need <= nargs <= len(d.params)]
        fams = collections.defaultdict(list)
        for d in ds: fams[s.anc(d.cls)[-1].id].append(d)
        if len(fams) <= 1: return ds
        h = [w for w in re.split(r'_+', re.sub(r's$', '', hint.lower())) if len(w) > 1]
        if h:
            good = [ds2 for r, ds2 in fams.items() if any(all(w in (os.path.basename(d.cls.path).lower() + (d.cls.name or '').lower() if len(w) > 2 else re.split(r'[_.]', os.path.basename(d.cls.path).lower())) for w in h) for d in ds2)]
            if 1 <= len(good) <= 2: return [x for g in good for x in g]
        if len(fams) == 2 and len(ds) <= 6: return ds
        return None
    def native_fn(s, ncls, n, k=None):
        if ncls and n in s.rbyimpl.get(ncls, {}): return [s.rbyimpl[ncls][n]]
        if ncls: return []
        c = s.rfuncs.get(n, [])
        if len(c) == 1 or not k: return c if len(c) == 1 else []
        named = set()
        for a in s.anc(k):
            if a.path not in s._named:
                s._named[a.path] = set(re.findall(r'\bGSSim\w+', open(SRC + '/' + a.path, errors='replace').read()))
            named |= s._named[a.path]
        c = [x for x in c if x['impl'] in named]
        return c if len(c) == 1 else []
    def rust_targets(s, nid):
        """GDScript functions one Rust function reaches, with the unresolved names."""
        if nid in s._rc: return s._rc[nid]
        s.rpar = getattr(s, 'rpar', {}); s.rpar[nid] = {}; script, emits, seen = rust_closure(s.rf, nid, s.rpar[nid]); out = {}; 
        def stock(x):  # listed in a Stock for its own file: gs-sim answers it and calls only an override
            return x.name in STOCK.get(os.path.basename(x.cls.path), ())
        for name, hint, nargs, src in script:
            if name in BUILTIN and name not in s.defs: continue
            if name in ('new',) or name not in s.defs: continue
            if name in BUILTIN and not any(h in ('self',) for h in (hint,)): 
                if len(s.defs[name]) > 2: continue
            ds = s.defs[name]; sf = s.rf[src]['stocked'].get(name)
            if sf:  # the function asks a Stock table about this name: the object is of that file's family
                near = [d for d in ds if any(os.path.basename(z.path) in sf for z in s.anc(d.cls)) or any(os.path.basename(z.path) in sf for y in s.desc(d.cls) for z in [y])]
                stem = lambda p: os.path.basename(p)[:-3].split('_', 1)[-1]; fam = {stem('/' + f) for f in sf}
                near += [d for d in ds if d not in near and any(stem(d.cls.path).startswith(f) or f.startswith(stem(d.cls.path)) for f in fam)]  # a twin of that file
                if not near and name in s.rf[src].get('xst', ()): near = ds
                ds = near
            ms = s.pick(ds, hint, nargs)
            if ms is None: s.ambig[('rust', s.rf[src]['file'], hint, name)].append(nid); continue
            for x in ms:
                if alien(s.rf[src], x.id) or cut((rid(s.rf[src]), rid2(s.rf[src])), (gid(x.id),)): continue
                if not stock(x): out[x.id] = ('rust', name, src)
                else: SKIPPED.add(x.id)
        for name, hint, src in emits:
            em = [k for k in s.sigdecl.get(name, ())]
            roots = {s.anc(k)[-1].id for k in em}; e = em[0] if len(roots) == 1 else None
            hit, _ = s.sig_connections(name, e)
            for c in hit:
                for x in c['tg'] + c['lamt']:
                    if not alien(s.rf[src], x) and not cut((rid(s.rf[src]), rid2(s.rf[src])), (gid(x),)): out[x] = ('rustsignal', name, src)
        s._rc[nid] = (out, emits, seen)
        return s._rc[nid]

    # ---- calls
    def calls_in(s, f, t, quiet=False):
        k = f.cls
        for m in re.finditer(r'(?<![\w$%])([A-Za-z_]\w*)\s*\(', t):
            n = m.group(1); p = m.start()
            if (t[:p].count('"') - t[:p].count('\\"')) & 1: continue
            if n == 'func' or n in KW and n != 'super' or re.search(r'func\s+$', t[:p]): continue
            dotted = p > 0 and t[p - 1] == '.'
            rcv = receiver_before(t, p - 1) if dotted else ''
            args = split_args(t[m.end():]); na = len(args); a0 = args[0] if args else ''
            am = re.match(r'\s*&?"(\w+)"\s*$', a0)
            if n in ('connect', 'disconnect', 'is_connected'): continue
            if n in ('call', 'call_deferred', 'callv', 'rpc', 'rpc_id', 'call_group', 'call_group_flags'):
                if n.startswith('call_group'): am = next((x for x in (re.match(r'\s*&?"(\w+)"\s*$', a) for a in args[1:]) if x), None)
                tt = s.t_chain(k, f, segs(rcv)) if rcv else ('cls', k)
                if am:
                    nm = am.group(1); cnt = None if n in ('callv', 'call_group', 'call_group_flags') else na - 1
                    if tt and tt[0] in ('cls', 'static'): yield s.methods(tt[1], nm), ('dyn', nm); continue
                    if tt and tt[0] == 'native':
                        nf = s.native_fn(tt[1], nm, k)
                        if nf: yield s.native(f, nf[0]), ('native', '%s.%s' % (nf[0]['impl'], nm))
                        continue
                    if nm in s.rfuncs and nm not in s.defs:
                        nf = s.native_fn(None, nm, k)
                        if nf: yield s.native(f, nf[0]), ('native', '%s.%s' % (nf[0]['impl'], nm))
                        elif not quiet: s.dyn[f.id].append((t[max(0, p - 30):p + 50], 'native name in several classes'))
                        continue
                    if nm in s.rfuncs and re.search(r'native|_rust$|_n$', rcv, re.I):
                        nf = s.native_fn(None, nm, k)
                        if nf: yield s.native(f, nf[0]), ('native', '%s.%s' % (nf[0]['impl'], nm))
                        elif not quiet: s.dyn[f.id].append((t[max(0, p - 30):p + 50], 'native name in several classes'))
                        continue
                    if nm in s.defs:
                        r = s.pick(s.defs[nm], rcv.split('.')[-1], cnt)
                        if r is None:
                            if not quiet: s.dyn[f.id].append((t[max(0, p - 30):p + 50], 'name in several classes'))
                        else: yield r, ('dyn', nm)
                    elif not quiet and nm not in BUILTIN: s.dyn[f.id].append((t[max(0, p - 30):p + 50], 'name not in GDScript (engine or content)'))
                    continue
                if rcv:
                    last = segs(rcv)[-1][0] if segs(rcv) else ''
                    if n in ('rpc', 'rpc_id'): yield s.methods(k, last), ('signal', last); continue
                    ms = s.methods(k, last)
                    if ms and not s.member(k, last) and '.' not in rcv: yield ms, ('callable', last); continue
                    if tt is None and '.' in rcv:
                        r = s.refs(f, rcv + ' ')
                        if r: yield r, ('callable', last); continue
                    h = s.held(s.slot(f, rcv))
                    if h: yield s.of_ids(f, h), ('callable', last); continue
                if not quiet: s.dyn[f.id].append((t[max(0, p - 30):p + 50], 'callable of unknown origin' if not a0 or not re.match(r'\s*\w+$', a0) else 'callable or name in a variable'))
                continue
            if n == 'emit' and rcv:
                sg = segs(rcv); last = sg[-1][0] if sg else ''; own = rcv[:rcv.rfind('.')] if '.' in rcv else ''
                yield s.emit(f, last, own, t, quiet), ('signal', last); continue
            if n == 'emit_signal':
                if am: yield s.emit(f, am.group(1), rcv, t, quiet), ('signal', am.group(1))
                elif not quiet: s.dyn[f.id].append((t[max(0, p - 30):p + 50], 'signal name in a variable'))
                continue
            if not dotted:
                if n == 'super': yield s.methods(k, f.name, True), ('super', n); continue
                ms = s.methods(k, n); x = k.parent
                while x and not ms: ms = s.methods(x, n); x = x.parent
                if ms: yield ms, ('self', n)
                continue
            if rcv == 'super': yield s.methods(k, n, True), ('super', n); continue
            if rcv.startswith('"'): continue
            tt = s.t_chain(k, f, segs(rcv)) if rcv else None
            if tt:
                if tt[0] in ('cls', 'static'):
                    if n == 'new': yield s.methods(tt[1], '_init')[:1], ('new', n)
                    else: yield s.methods(tt[1], n), ('typed', n)
                    continue
                if tt[0] == 'native':
                    nf = s.native_fn(tt[1], n, k)
                    if nf: yield s.native(f, nf[0]), ('native', '%s.%s' % (nf[0]['impl'], n))
                    elif tt[1] is None and n in s.rfuncs and not quiet: s.ambig[('gd', f.cls.path, rcv, 'native ' + n)].append(f.id)
                    continue
                if tt[0] == 'arr' or tt[1] not in GENERIC: continue
            if n in s.rfuncs and (n not in s.defs or s.unknown_native(k, rcv) or re.search(r'native|_rust$|_crate$|_sim$', rcv, re.I)):
                nf = s.native_fn(None, n, k)
                if nf: yield s.native(f, nf[0]), ('native', '%s.%s' % (nf[0]['impl'], n))
                elif not quiet and n not in BUILTIN: s.ambig[('gd', f.cls.path, rcv, 'native ' + n)].append(f.id)
                continue
            if na >= 3 and n in s.rfuncs and not any(len(d.params) >= na for d in s.defs.get(n, ())):
                rc = [x for x in s.rfuncs[n] if x['np'] == na]
                if len(rc) == 1: yield s.native(f, rc[0]), ('native', '%s.%s' % (rc[0]['impl'], n)); continue
            if n in BUILTIN or n not in s.defs: continue
            r = s.pick(s.defs[n], rcv.split('.')[-1], na)
            if r is None:
                if not quiet: s.ambig[('gd', f.cls.path, rcv, n)].append(f.id)
            else: yield r, ('untyped', n)
    def unknown_native(s, k, rcv):
        mem = s.member(k, rcv) if re.match(r'\w+$', rcv) else None
        return bool(mem and mem[1][0] in ('Object', 'RefCounted', None, 'Node') and re.search(r'native|driver', rcv + (mem[1][1] or ''), re.I))
    def of_ids(s, f, ids):
        out = []
        for i in ids:
            if i[0] == 'native': out += s.native(f, s.rf[i[1]])
            else: out.append(s.c[i[0]].funcs[i[1]])
        return out
    def native(s, f, x):
        s.natcalls[f.id].add(x['nid'])
        return []          # followed in reach(), so the Rust path is kept
    def emit(s, f, sig, own, t, quiet):
        tt = s.t_chain(f.cls, f, segs(own)) if own else ('cls', f.cls)
        em = tt[1] if tt and tt[0] in ('cls', 'static') else None
        if em is None and len({s.anc(k)[-1].id for k in s.sigdecl.get(sig, ())}) == 1: em = s.sigdecl[sig][0]
        hit, maybe = s.sig_connections(sig, em)
        if not quiet: s.emits.append((f.id, sig, em.id if em else None, t[:80], hit, maybe))
        ids = {x for c in hit for x in c['tg'] + c['lamt']}
        for c in hit:
            for x in c['nat']: s.natcalls[f.id].add(x)
        return [s.c[i].funcs[j] for i, j in ids if i in s.c and j in s.c[i].funcs]

    # ---- fallbacks that run only without gs-sim, and side guards
    def nativey(s, f, expr):
        expr = expr.strip()
        if re.search(r'ClassDB\.class_exists|GSSim\.(has|enabled|present)\b', expr): return True
        if not re.match(r'[\w.]+$', expr): return False
        t = s.t_chain(f.cls, f, segs(expr))
        return t[0] == 'native' if t else bool(re.search(r'native', expr.split('.')[-1], re.I))
    def dead_lines(s, f):
        L = f.lines; out = set()
        def block_end(i):
            j = i + 1
            while j < len(L) and L[j][1] > L[i][1]: j += 1
            return j
        for i, (n, ind, t, _) in enumerate(L):
            m = re.match(r'if\s+(.*?):\s*(.*)$', t)
            if not m: continue
            c, inline = m.group(1).strip(), m.group(2); body = els = False
            q = re.match(r'(.+?)\s*==\s*null$', c) or re.match(r'not\s+([\w.]+)$', c) or re.match(r'not\s+((?:ClassDB\.class_exists|GSSim\.has)\(.*\))$', c)
            if q and s.nativey(f, q.group(1)): body = True
            q = re.match(r'(.+?)\s*!=\s*null$', c) or re.match(r'([\w.]+|(?:ClassDB\.class_exists|GSSim\.has)\([^()]*\))$', c)
            if not body and q and s.nativey(f, q.group(1)): els = True
            if not body and not els: continue
            j = block_end(i)
            if body: out.update(range(i + 1, j))
            if els:
                last = [x for x in L[i + 1:j] if x[1] == L[i + 1][1]] if j > i + 1 else []
                ret = inline.startswith('return') or (last and re.match(r'return\b', last[-1][2]))
                if j < len(L) and L[j][1] == ind and re.match(r'else\s*:', L[j][2]): out.update(range(j, block_end(j)))
                elif ret:
                    x = j
                    while x < len(L) and L[x][1] >= ind: out.add(x); x += 1
        return out

    def analyze(s, f):
        dead = s.dead_lines(f); f.deadset = dead
        f.dead = sum(f.lines[i][3] for i in dead); f.total = f.siglines + sum(l[3] for l in f.lines)
        for i, (n, ind, t, nl) in enumerate(f.lines):
            if i in dead: continue
            for tg, info in s.calls_in(f, t):
                for x in tg: s.edges[f.id].append((x.id, info[0], info[1]))
            if 'connect(' not in t:
                for x in s.refs(f, t): s.edges[f.id].append((x.id, 'ref', x.name))
            if s.accessors:
                for w in re.finditer(r'(?<![\w"$%])([a-z_]\w*)\b(?!\s*\()', t):
                    a = s.accessors.get(w.group(1))
                    if not a or t[:w.start()].count('"') % 2: continue
                    p = w.start(); wr = bool(re.match(r'\s*[-+*/|]?=(?!=)', t[w.end():])); kind = 'set' if wr else 'get'
                    if p and t[p - 1] == '.':
                        tt = s.t_chain(f.cls, f, segs(receiver_before(t, p - 1)))
                        ms = s.methods(tt[1], '@%s.%s' % (w.group(1), kind)) if tt and tt[0] in ('cls', 'static') else []
                    elif w.group(1) in f.params or f.name.startswith('@' + w.group(1) + '.'): continue
                    else: ms = s.methods(f.cls, '@%s.%s' % (w.group(1), kind))
                    for x in ms: s.edges[f.id].append((x.id, 'accessor', x.name))

    def is_ui(s, f):
        k = f.cls; root = k
        while root.parent: root = root.parent
        p = root.path; repo, _, rel = p.partition('/')
        if repo in ('gs-ui', 'gs-menu', 'gs-hud', 'gs-browser', 'gs-console', 'gs-editor', 'gs-workbench', 'gs-mobile', 'gs-settings'): return True
        if UIPATH.search(re.sub(r'^addons/', '', rel)): return True
        return bool(CONTROLS.match(s.engine_base(k)) or CONTROLS.match(s.engine_base(root)))
    def is_hook(s, f):
        top = [a.funcs[f.name] for a in s.anc(f.cls) if f.name in a.funcs][-1:]
        if not top or f.name.startswith('@') or f.name in ROOTS: return False
        b = top[0]
        trivial = len(b.lines) <= 1 and (not b.lines or re.match(r'(pass|return(\s+(true|false|null|[\d.\-]+|&?"\w*"|\[\]|\{\}|\w+|Vector\w+\.ZERO|Color\.\w+))?)$', b.lines[0][2]))
        said = re.search(r'\boverrid|\bhook\b|subclass|a game (?:may|can)|for a game to', b.doc, re.I)
        return bool(trivial and (said or (len([d for d in s.desc(b.cls) if f.name in d.funcs]) > 0) or not b.lines or b.lines[0][2] == 'pass'))

    # ---- reach
    def reach(s):
        RSRC = {}
        fn = {f.id: f for f in s.fns}
        text = None
        ui = {f.id for f in s.fns if s.is_ui(f)}; hook = {f.id for f in s.fns if s.is_hook(f)}
        roots = {}
        for f in s.fns:
            if f.name in ROOTS and len(f.params) == (0 if f.name in ('_draw', '_process_modification') else 1) and not (f.name == '_draw' and f.ret not in (None, 'void')): roots[f.id] = 'engine ' + f.name
            if f.name == '_notification' and any('NOTIFICATION_' in l[2] and re.search(r'NOTIFICATION_(INTERNAL_)?(PHYSICS_)?PROCESS', l[2]) for l in f.lines): roots[f.id] = 'notification process'
        for x, sig, at in s.framecbs:
            if x in fn: roots.setdefault(x, 'signal %s at %s' % (sig, at))
        used = set()
        for path in {k.path for k in s.c.values()}: used |= named(path)
        used |= {x['impl'] for x in s.rf if x['impl'] and x['impl'] not in NAMED_ANY}
        nroots = {x['nid']: 'Rust node %s.%s' % (x['impl'], x['name']) for x in s.rf if x['rootfn'] and x['impl'] in used}
        uiimpl = set(); fcb = set()
        for c in {s.rf[x]['impl'] for x in nroots}:
            ks = [k for k in s.c.values() if c == k.extends]
            if CONTROLS.match(RBASE.get(c, '')) or ks and all(next(iter(k.funcs.values())).id in ui if k.funcs else True for k in ks) and any(k.funcs for k in ks): uiimpl.add(c)
        for x, sig, at in s.nat_frame: nroots[x] = 'Rust on signal ' + sig
        for x in s.rf:
            if x['framecb'] and x['impl'] in used or x['framecb'] and not x['impl']:
                for y in s.rf:
                    if y['file'] == x['file'] and y['func'] and y['gname'] in x['cbs']: nroots[y['nid']] = 'Rust on a frame signal'; fcb.add(y['nid'])
        def rpath(nid, src):
            o = []; p = s.rpar[nid]; y = src
            while y is not None and len(o) < 40: o.append(rid2(s.rf[y])[5:]); y = p.get(y)
            return '(' + ' <- '.join(o) + ')'
        roots = {k: v for k, v in roots.items() if not cut(('root',), (gid(k),))}; nroots = {k: v for k, v in nroots.items() if not cut(('root',), (rid(s.rf[k]), rid2(s.rf[k]), 'rust ' + str(s.rf[k]['impl']) + '.' + s.rf[k]['name']))}
        def succ(x):
            for to, kind, nm in s.edges.get(x, ()):
                if not cut((gid(x),), (gid(to),)): yield to, kind, nm, None
            for nid in s.natcalls.get(x, ()):
                if cut((gid(x),), (rid(s.rf[nid]), rid2(s.rf[nid]))): continue
                for to, (kind, nm, src) in s.rust_targets(nid)[0].items(): yield to, kind + rpath(nid, src), nm, src
        def ev(to, kind, nm):
            n = to[1]
            if to in roots: return False
            if kind.startswith(('signal', 'rustsignal')): return not TICKISH.search(nm)
            return bool(EVENTNAME.match(n)) and not TICKISH.search(n)
        def load(to): return bool(re.search(r'prewarm|warm_up|warmup', to[1]) or LOADNAME.match(to[1])) and to not in roots and not (TICKISH.search(to[1]) and not to[1].startswith(('_ready', '_init')))
        par = {}; evs = []; lds = []; uis = []; rustentry = {}
        def walk(start, stop_ui, stop_ev, taken):
            seen = {}; st = list(start)
            for x in start: seen[x] = 1
            while st:
                x = st.pop()
                for to, kind, nm, src in succ(x):
                    if to not in fn: continue
                    if src is not None or kind.startswith('rust'): rustentry.setdefault(to, (nm, src)); RSRC.setdefault(to, set()).add('%s:%d:%s' % (s.rf[src]['file'].replace('gs-sim-gdext/src/', ''), s.rf[src]['line'], s.rf[src]['name']) if src is not None else '?')
                    if to in seen: continue
                    if load(to): lds.append((to, x)); continue
                    if to in taken: continue
                    if stop_ui and to in ui: uis.append((to, x)); continue
                    if stop_ev and ev(to, kind, nm): evs.append((to, x)); continue
                    seen[to] = 1; par[to] = (x, kind); st.append(to)
            return set(seen)
        first = []; inpfirst = []
        for nid, why in nroots.items():
            for to, (kind, nm, src) in s.rust_targets(nid)[0].items():
                if to not in fn: continue
                rustentry.setdefault(to, (nm, src)); RSRC.setdefault(to, set()).add('%s:%d:%s' % (s.rf[src]['file'].replace('gs-sim-gdext/src/', ''), s.rf[src]['line'], s.rf[src]['name']) if src is not None else '?'); par.setdefault(to, (('rust', why), kind + rpath(nid, src)))
                if load(to): lds.append((to, None))
                elif to in ui or s.rf[nid]['impl'] in uiimpl and nid not in fcb: uis.append((to, None))
                elif ev(to, kind, nm): evs.append((to, None))
                elif s.rf[nid]['name'] in ('input', 'unhandled_input', 'unhandled_key_input', 'gui_input', 'shortcut_input'): inpfirst.append(to)
                else: first.append(to)
        # receive paths: a packet is an event
        recv = [f.id for f in s.fns if f.id not in ui and (re.match(r'_?(receive|recv)\w*$|_(srv|cl|rpc)_\w+$', f.name) or f.name.startswith('_on_packet') or f.id in s.msgs)]
        simroots = [r for r in roots if r not in ui]; uiroots = [r for r in roots if r in ui]
        T = walk(simroots + first + inpfirst, True, True, set())
        inp = [x for x in simroots if x[1].endswith('input')]
        keep = dict(par); TT = walk([x for x in simroots if x not in inp] + first, True, True, set()); par.clear(); par.update({**keep, **{k2: v2 for k2, v2 in par.items() if k2 in TT}}); inponly = T - TT
        U = walk(uiroots + [x for x, _ in uis], False, True, T)
        evt = [e for e in dict.fromkeys(x for x, frm in evs if frm is None or frm in T)] 
        V = walk([x for x in evt + recv if x not in T and x not in U and not load(x)], True, False, T | U) - T - U
        U2 = walk([x for x, _ in evs if x not in V and x not in T and x not in U] , False, False, T | U | V) - T - U - V
        L = {x for x, _ in lds} - T - U - V - U2
        cat = {}
        for x in L: cat[x] = 'load'
        for x in U2: cat[x] = 'uievent'
        for x in V: cat[x] = 'b'
        for x in U: cat[x] = 'c'
        for x in T: cat[x] = 'a'
        for x in list(cat):
            if cat[x] in 'ab' and re.search(r'prewarm|warmup|_warm\b|_warm[_.]|load_gate|load_timeline|loading/', x[0]): cat[x] = 'load'
            elif cat[x] in 'ab' and '/maps/' in x[0] and x not in roots and not TICKISH.search(x[1]): cat[x] = 'load'
        for x in ui & (T | V): cat[x] = 'c'
        for x in hook & (T | V | U): cat[x] = 'd'
        live = T | U | V
        natlive = set(nroots)
        for x in live: natlive |= s.natcalls.get(x, set())
        nseen = set()
        for x in natlive: nseen |= s.rust_targets(x)[2]
        # forward-only functions
        memo = {}
        def fwd(x, d=0):
            if x in memo: return memo[x]
            memo[x] = False; f = fn[x]; nat = bool(s.natcalls.get(x)); ok = True
            body = [l for i, l in enumerate(f.lines) if i not in f.deadset]
            if any(re.match(r'(for|while|await)\b', l[2]) or ' await ' in l[2] for l in body): ok = False
            if ok:
                for to, kind, nm in s.edges.get(x, ()):
                    if kind == 'ref' or to not in fn or to == x: continue
                    if d > 3 or not fwd(to, d + 1): ok = False; break
                    nat = nat or bool(s.natcalls.get(to))
            if ok and (s.dyn.get(x) or any(x in v for kk, v in s.ambig.items() if kk[0] == 'gd' and kk[1] == f.cls.path)): ok = False
            work = 0
            for l in body:
                t = l[2]
                if re.match(r'(if|elif|else|match|return|pass|var|super)\b', t): continue
                if re.search(r'\w\s*\(', t) and nat: continue
                work += 1
            memo[x] = r = ok and (nat and work <= 2 or not [l for l in body if l[2] not in ('pass', 'return')])
            return r
        rootlist = []
        allroots = dict(roots)
        for x, (nm, src) in rustentry.items():
            if x in live and x not in allroots: allroots[x] = 'called by Rust %s:%d' % ((s.rf[src]['file'].replace('gs-sim-gdext/src/', ''), s.rf[src]['line']) if src is not None else ('?', 0))
        for x, why in allroots.items():
            f = fn[x]; calls = list(dict.fromkeys(nm for to, kind, nm in s.edges.get(x, ()) if kind not in ('ref', 'accessor')))
            rootlist.append((x, why, bool(fwd(x)), calls, ['%s.%s' % (s.rf[i]['impl'], s.rf[i]['gname']) for i in s.natcalls.get(x, ())]))
        def chain(x):
            out = []; seen = set()
            while x in par and x not in seen and len(out) < 60:
                seen.add(x); x, kind = par[x]; out.append(x[1] + " ~" + kind if x[0] == "rust" else "%s::%s ~%s" % (os.path.basename(x[0]), x[1], kind))
            return ' < '.join(out)
        info = {x: (f.cls.path, f.line, f.total, f.dead, f.doc[:170], f.marker.strip(), chain(x), bool(f.lines) and f.lines[0][2] != 'pass') for x, f in fn.items() if x in cat or x in allroots}
        # signals
        sigs = []
        for fid, sig, em, t, hit, maybe in s.emits:
            if fid in live and cat.get(fid) != 'load': sigs.append(('gd', '%s:%s' % fid, cat[fid], sig, em, hit, maybe))
        for nid in nseen:
            for sig, hint in s.rf[nid]['emits']:
                ds = s.sigdecl.get(sig, ()); rs = {s.anc(k)[-1].id for k in ds}; e = ds[0] if len(rs) == 1 else None
                hit, maybe = s.sig_connections(sig, e)
                sigs.append(('rust', 'gs-sim/%s:%s' % (s.rf[nid]['file'], s.rf[nid]['name']), 'rust', sig, e.id if e else None, hit, maybe))
        sigs = [(l, at, c, sg, em, [(c2['at'], c2['tg'], c2['lam'], [s.rf[i]['gname'] for i in c2['nat']], c2['h']) for c2 in hit], [(c2['at'], c2['h']) for c2 in maybe]) for l, at, c, sg, em, hit, maybe in sigs]
        dyn = [('%s:%s' % x, a, b) for x in live for a, b in s.dyn.get(x, ())]
        amb = [k for k, v in s.ambig.items() if (k[0] == 'gd' and any(x in live for x in v)) or (k[0] == 'rust' and any(x in nseen or x in natlive for x in v))]
        bare = [(s.rf[n]['file'], s.rf[n]['name'], s.rf[n]['bare']) for n in nseen if s.rf[n]['bare']]
        aw = []
        for f in s.fns:
            lo = [l for l in f.lines if l[2].startswith('while ')]
            for l in lo:
                i = f.lines.index(l); j = i + 1
                while j < len(f.lines) and f.lines[j][1] > l[1]:
                    if re.search(r'await .*(process_frame|physics_frame)', f.lines[j][2]): aw.append('%s:%s' % f.id); break
                    j += 1
        return dict(name=s.name, inponly=inponly, cat=cat, info=info, roots=rootlist, sigs=sigs, dyn=dyn, amb=amb, bare=bare, awaits=sorted(set(aw)), nfn=len(s.fns),
                    nroots=sorted(nroots.values()), edges={x: sorted({t for t, _, _ in s.edges.get(x, ())}) for x in live}, rsrc=dict(RSRC)) 


RBASE = {}
def load_bases():
    for dp, dn, fl in os.walk(SRC + '/gs-sim/rust/crates'):
        for f in fl:
            if f.endswith('.rs'):
                for m in re.finditer(r'#\[class\([^]]*?\bbase\s*=\s*(\w+)[^]]*\)\](?:\s*#\[[^]]*\])*\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+(\w+)', open(os.path.join(dp, f), errors='replace').read()): RBASE[m.group(2)] = m.group(1)
NAMED = {}; NAMED_ANY = set()
def named(path):
    """The gs-sim classes a script file names anywhere, its `extends` line included."""
    if path not in NAMED:
        NAMED[path] = set(re.findall(r'\bGSSim\w+', open(os.path.join(SRC, path), errors='replace').read()))
    return NAMED[path]
STOCK = collections.defaultdict(set); SKIPPED = set()
def load_stock():
    for dp, dn, fl in os.walk(SRC + '/gs-sim/rust/crates'):
        for f in fl:
            if f.endswith('.rs'):
                t = open(os.path.join(dp, f), errors='replace').read(); t = INNER.sub(r'Stock::new("\1",', t)
                for m in re.finditer(r'Stock::new\(\s*"([^"]+)"\s*,\s*&\[(.*?)\]', t, re.S): STOCK[m.group(1)].update(re.findall(r'"(\w+)"', m.group(2)))
                if 'Stock::new(' in t:
                    for m in re.finditer(r'Stock::new\(\s*"([^"]+)"\s*,\s*(?:&)?([A-Z_]+)', t):
                        k = re.search(m.group(2) + r'\s*:[^=]*=\s*&?\[(.*?)\]', t, re.S)
                        if k: STOCK[m.group(1)].update(re.findall(r'"(\w+)"', k.group(1)))


def load_gd():
    classes = {}
    for repo in sorted(os.listdir(SRC)):
        for dp, dn, fl in os.walk(SRC + '/' + repo):
            dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
            for f in sorted(fl):
                if f.endswith('.gd') and not SKIP_FILE.search(f):
                    p = os.path.join(dp, f); parse_file(p, os.path.relpath(p, SRC), classes)
    return classes


def job(a):
    name, repos = a
    sys.setrecursionlimit(5000)
    global UNI; UNI = name
    r = Universe(name, CLASSES, repos, RUST).reach()
    sys.stderr.write('done %s\n' % name)
    return r


def main():
    global CLASSES, RUST
    os.makedirs(OUT, exist_ok=True)
    if os.path.exists(OUT + '/cold-used.tsv'): os.remove(OUT + '/cold-used.tsv')
    load_cuts(ARGS.cold or SRC + '/gs-sim/ci/trace-cold.tsv'); load_repos(ARGS.repos or SRC + '/gs-sim/ci/trace-repos.tsv')
    load_bases(); load_stock(); CLASSES = load_gd(); RUST = load_rust(); load_helpers(RUST)
    for k in CLASSES.values(): NAMED_ANY.update(named(k.path))
    owner = {}
    for k in CLASSES:
        m = re.match(r'([^/]+)/addons/([^/]+)/', k)
        if m: owner[m.group(2)] = m.group(1)
    links = collections.defaultdict(set)
    for r in os.listdir(SRC):  # the addons a repository links are the /addons/<name> lines of its .gitignore
        if os.path.exists(SRC + '/' + r + '/.gitignore'):
            links[r].update(owner[a] for a in re.findall(r'^/addons/(\w+)/?\s*$', open(SRC + '/' + r + '/.gitignore').read(), re.M) if a in owner)
    games = [r for r in sorted(os.listdir(SRC)) if re.match(r'(game|mg)-', r) and any(k.startswith(r + '/') for k in CLASSES)] + EXTRA['game']
    jobs = [(g, {g} | links[g]) for g in games]
    addons = set(owner.values()) | set(EXTRA['pack'])
    jobs.append(('(all addons)', addons))
    if ARGS.only: jobs = [j for j in jobs if j[0] in ARGS.only.split(',')]
    with multiprocessing.get_context('fork').Pool(4, maxtasksperchild=1) as p: res = p.map(job, jobs, chunksize=1)
    return res


# ---------------------------------------------------------------- report
ORDER = {'a': 0, 'b': 1, 'c': 2, 'd': 3, 'uievent': 4, 'load': 5}
BACKGROUND = re.compile(r'annotat|cache|auth|http|cloud|report|profil|upload|stats|/store|_store|save|rotation|catalogue|cut_|carve|jobs?[_./]|voxel_build|download|account|leaderboard|achiev|/ban|moderation|/log|_log[_.]|quest|rank_sync|workshop|unload|nav_(?:bake|build|gen)', re.I)


def merge(res):
    """One record per function, over every game: the hottest category any game gives it."""
    R = {}
    for r in res:
        for x, c in r['cat'].items():
            m = R.setdefault(x, dict(cat=c, games=[], input=True, info=None, by={}))
            m['by'][r['name']] = c
            if c == 'a' and x not in r['inponly']: m['input'] = False
    for x, m in R.items():
        cs = set(m['by'].values())
        m['cat'] = 'd' if 'd' in cs and not cs & {'c'} else min(cs, key=ORDER.get)
        for r in res:
            if m['by'].get(r['name']) == m['cat']:
                m['games'].append(r['name']); m['info'] = m['info'] or r['info'].get(x)
        if m['info'] is None: m['info'] = next(r['info'][x] for r in res if x in r['info'])
        m['sub'] = ('input' if m['input'] else 'background' if BACKGROUND.search(x[0].split('/', 1)[1]) else 'tick') if m['cat'] == 'a' else ''
    return R


def report(res):
    R = merge(res); short = lambda r: re.sub(r'^(game|mg|gs)-', '', r)
    with open(OUT + '/tick-trace.tsv', 'w') as h:
        h.write('category\tkind\trepo\tfile\tline\tfunction\tlines\treached_from\tgames\n')
        for x, m in sorted(R.items(), key=lambda t: (t[1]['cat'], t[0][0], t[1]['info'][1])):
            if m['cat'] in ('a', 'b'):
                rp, path = x[0].split('::')[0].split('/', 1); inner = x[0].split('::')[1] + '.' if '::' in x[0] else ''
                games = ' '.join(short(g) for g in m['games'] if g != '(all addons)') or 'no game'
                h.write('\t'.join([m['cat'], m['sub'] or 'event', rp, path, str(m['info'][1]), inner + x[1], str(m['info'][2]), m['info'][6] or 'root', games]) + '\n')
    used = sorted(set(open(OUT + '/cold-used.tsv'))) if os.path.exists(OUT + '/cold-used.tsv') else []
    open(OUT + '/cold-used.tsv', 'w').writelines(used)
    n = collections.Counter(m['cat'] + (':' + m['sub'] if m['sub'] else '') for m in R.values())
    print(' '.join('%s=%d' % x for x in sorted(n.items())), 'cold edges used=%d' % len(used))


if __name__ == '__main__': report(main())
