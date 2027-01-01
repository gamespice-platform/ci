"""Fixtures for the efficiency gates. Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

S = os.path.join(os.path.dirname(__file__), "..", "scripts")
sys.path.insert(0, S)  # effgate, for the tests that import it


def run(script, *args):
    r = subprocess.run([sys.executable, os.path.join(S, script), *args], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def project(files):
    d = tempfile.mkdtemp()
    for name, body in files.items():
        p = os.path.join(d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(body)
    return d


def long_func(name, n):
    return "func %s():\n" % name + "".join("\tvar a%d = %d\n" % (i, i) for i in range(n)) + "\n"


class Size(unittest.TestCase):
    def test_ratchet(self):
        d = project({"a.gd": long_func("big", 90) + long_func("ok", 10)})
        code, out = run("check-size.py", d)
        self.assertEqual(code, 1)
        self.assertIn("a.gd::big", out)
        self.assertNotIn("a.gd::ok", out)
        self.assertEqual(run("check-size.py", "--init", d)[0], 0)
        self.assertEqual(run("check-size.py", d)[0], 0)
        self.assertEqual(run("check-size.py", "--init", d)[0], 1)  # never overwrites
        # Growing a known violation fails; a new one fails; --update refuses to add.
        with open(os.path.join(d, "a.gd"), "w") as fh:
            fh.write(long_func("big", 95) + long_func("new", 85))
        self.assertEqual(run("check-size.py", d)[0], 1)
        self.assertEqual(run("check-size.py", "--update", d)[0], 1)
        # Shrinking: --update drops the fixed one and lowers the other.
        with open(os.path.join(d, "a.gd"), "w") as fh:
            fh.write(long_func("big", 85))
        self.assertEqual(run("check-size.py", "--update", d)[0], 0)
        tsv = open(os.path.join(d, "ci/efficiency/size.tsv")).read()
        self.assertIn("a.gd::big\t86", tsv)

    def test_next_funcs_header_is_not_charged(self):
        import effgate
        src = ("func a():\n\tpass\n\n# -- section --\n## doc of b\nfunc b():\n\t# inside b\n\tpass\n"
               "# dedented comment inside b\n\tpass\n\n# trailing file comment\n").split("\n")
        got = {name: (s, e) for name, s, e in effgate.functions(src)}
        self.assertEqual(got["a"], (0, 1))
        self.assertEqual(got["b"], (5, 9))

    def test_file_budget(self):
        d = project({"b.gd": "var x = 1\n" * 801})
        self.assertIn("b.gd", run("check-size.py", d)[1])
        d = project({"b.gd": "var x = 1\n" * 800})
        self.assertEqual(run("check-size.py", d)[0], 0)


HAZ = """extends Node
func _process(delta):
\tvar n = $Label
\tvar l = get_nodes_in_group("x")
\tvar a = []
\ttext = "a" + str(delta)
\thelper()
\tsignal_thing.connect(_f)
\tvar ok = "# not $Comment"  # get_node("x")

func helper():
\tvar r = load("res://a.tres")
\tget_node("B")

func cold():
\tvar n = $Label
\tvar r = preload("res://a.tres")

func other():
\tif not s.is_connected(_f):
\t\ts.connect(_f)
"""


class Hazards(unittest.TestCase):
    def test_kinds_and_reach(self):
        d = project({"h.gd": HAZ})
        code, out = run("check-frame-hazards.py", d)
        self.assertEqual(code, 1)
        for k in ("_process::node_lookup", "_process::group_lookup", "_process::alloc_array",
                  "_process::string_build", "_process::connect_unguarded", "helper::load", "helper::node_lookup"):
            self.assertIn(k, out)
        self.assertNotIn("cold", out)
        self.assertNotIn("other", out)
        self.assertIn("_process::node_lookup 1 ", out)  # the comment and the string are not counted

    def test_baseline(self):
        d = project({"h.gd": HAZ})
        self.assertEqual(run("check-frame-hazards.py", "--init", d)[0], 0)
        self.assertEqual(run("check-frame-hazards.py", d)[0], 0)
        with open(os.path.join(d, "h.gd"), "a") as fh:
            fh.write("\nfunc _physics_process(d):\n\tfind_children(\"*\")\n")
        self.assertEqual(run("check-frame-hazards.py", d)[0], 1)


BLOCK = "".join("\tprint(%d)\n\tx = %d + y\n" % (i, i) for i in range(20))


class Duplication(unittest.TestCase):
    def test_copy_detected_and_ratchet(self):
        d = project({"a.gd": "func f():\n" + BLOCK, "b.gd": "# other\nfunc g():\n\t\t" + BLOCK.replace("\t", "  ").strip() + "\n",
                     "c.gd": "func h():\n\tprint(1)\n"})
        code, out = run("check-duplication.py", d)
        self.assertEqual(code, 1)
        self.assertIn("a.gd", out)
        self.assertIn("b.gd", out)
        self.assertNotIn("c.gd", out)
        self.assertEqual(run("check-duplication.py", "--init", d)[0], 0)
        self.assertEqual(run("check-duplication.py", d)[0], 0)
        with open(os.path.join(d, "c.gd"), "w") as fh:
            fh.write("func h():\n" + BLOCK)
        self.assertEqual(run("check-duplication.py", d)[0], 1)

    def test_repeating_table_is_not_a_copy(self):
        d = project({"t.gd": "var t = [\n" + "\t1,\n" * 100 + "]\n"})
        self.assertEqual(run("check-duplication.py", d)[0], 0)

    def test_cross(self):
        a = project({"a.gd": "func f():\n" + BLOCK})
        b = project({"z.gd": "func f():\n" + BLOCK})
        code, out = run("check-duplication.py", "--cross", a, b)
        self.assertEqual(code, 0)
        self.assertIn("1 span repositories", out)

    def test_siblings_gate(self):
        parent = tempfile.mkdtemp()
        def game(name, files):
            d = os.path.join(parent, name)
            for n, body in files.items():
                os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
                with open(os.path.join(d, n), "w") as fh:
                    fh.write(body)
            open(os.path.join(d, "project.godot"), "w").close()
            subprocess.run(["git", "init", "-q", d])
            subprocess.run(["git", "-C", d, "add", "-A"])
            return d
        me = game("game-a", {"net.gd": "func f():\n" + BLOCK, "own.gd": "func g():\n\tprint(1)\n"})
        game("game-b", {"x/net_copy.gd": "func f():\n" + BLOCK})
        game("gs-addon", {"a.gd": "func h():\n" + BLOCK.replace("print", "push")})
        code, out = run("check-duplication.py", "--siblings", parent, me)
        self.assertEqual(code, 0)
        self.assertIn("skipped", out)  # not opted in
        self.assertEqual(run("check-duplication.py", "--siblings", parent, "--init", me)[0], 0)
        with open(os.path.join(me, "ci/efficiency/cross-duplication.tsv")) as fh:
            base = fh.read()
        self.assertIn("net.gd\t", base)
        self.assertNotIn("own.gd", base)
        self.assertEqual(run("check-duplication.py", "--siblings", parent, me)[0], 0)
        with open(os.path.join(me, "own.gd"), "w") as fh:
            fh.write("func g():\n" + BLOCK)  # a new copy of another game's code
        code, out = run("check-duplication.py", "--siblings", parent, me)
        self.assertEqual(code, 1)
        self.assertIn("own.gd", out)
        self.assertIn("GameSpice addon", out)
        listed = os.path.join(parent, "touched.txt")
        with open(listed, "w") as fh:
            fh.write("net.gd\n")
        self.assertEqual(run("check-duplication.py", "--siblings", parent, "--only-from", listed, me)[0], 0)
        with open(listed, "w") as fh:
            fh.write("own.gd\n")
        self.assertEqual(run("check-duplication.py", "--siblings", parent, "--only-from", listed, me)[0], 1)

    def test_siblings_skip_clones_and_hidden(self):
        # vjudge-solid: a hidden worktree (.wt-*) or a second clone of the game itself (same origin) must not count as
        # another game, or every line of the game reads as copied; a second clone of a sibling counts once.
        parent = tempfile.mkdtemp()
        body = {"u.gd": "func u():\n" + BLOCK.replace("print", "emit")}

        def game(name, origin):
            d = os.path.join(parent, name)
            os.makedirs(d)
            for n, text in body.items():
                with open(os.path.join(d, n), "w") as fh:
                    fh.write(text)
            open(os.path.join(d, "project.godot"), "w").close()
            subprocess.run(["git", "init", "-q", d])
            subprocess.run(["git", "-C", d, "remote", "add", "origin", origin])
            subprocess.run(["git", "-C", d, "add", "-A"])
            return d
        me = game("game-c", "git@github.com:org/game-c.git")
        game(".wt-game-c", "git@github.com:org/game-c.git")
        game("game-c-old", "https://github.com/org/game-c")
        self.assertEqual(run("check-duplication.py", "--siblings", parent, "--init", me)[0], 0)
        with open(os.path.join(me, "ci/efficiency/cross-duplication.tsv")) as fh:
            self.assertNotIn("u.gd", fh.read())
        game("game-d", "git@github.com:org/game-d.git")
        game("game-d-2", "ssh://git@github.com/org/game-d")
        code, out = run("check-duplication.py", "--siblings", parent, me)
        self.assertEqual(code, 1)  # a real other game shares u.gd
        self.assertIn("u.gd", out)
        self.assertNotIn("game-c-old", out)
        self.assertNotIn("game-d-2", out)


    def test_origin_url_spellings(self):
        # vjudge-second-review-1 #4: an ssh URL with a port read as host/2222/org/r and missed its scp-form twin.
        import importlib.util
        spec = importlib.util.spec_from_file_location("check_duplication", os.path.join(S, "check-duplication.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        same = ["git@github.com:Org/Game-C.git", "git@github.com:org/game-c", "ssh://git@github.com/org/game-c.git",
                "ssh://git@github.com:22/org/game-c", "ssh://github.com:2222/org/game-c.git/", "https://github.com/org/game-c",
                "https://user:tok@github.com/org/game-c.git", "git+ssh://git@github.com/org/game-c", "github.com:org/game-c"]
        self.assertEqual({m.norm_url(u) for u in same}, {"github.com/org/game-c"})
        self.assertNotEqual(m.norm_url("git@github.com:org/game-c2.git"), m.norm_url("git@github.com:org/game-c.git"))
        self.assertNotEqual(m.norm_url("git@gitlab.com:org/game-c"), m.norm_url("git@github.com:org/game-c"))
        self.assertEqual(m.norm_url("/home/gamedev/godot/game-c/.git"), m.norm_url("file:///home/gamedev/godot/game-c"))
        self.assertEqual(m.norm_url(""), "")

COMMENTS = """extends Node
# one
# two
# three
# four
var a = 1
# ---- Section ----
## A doc line.
# var x = 5
# print(x)
# fixed 2026-10-01, used to crash
# plain prose about the player
func f():
\tpass
"""


class Comments(unittest.TestCase):
    def test_kinds(self):
        d = project({"c.gd": COMMENTS})
        code, out = run("check-comments.py", d)
        self.assertEqual(code, 1)
        for k in ("long_block", "banner", "commented_code 2", "history 1"):
            self.assertIn(k, out)
        self.assertNotIn("plain prose", out)

    def test_three_lines_is_fine(self):
        d = project({"c.gd": "# a\n# b\n# c\nvar x = 1\n"})
        self.assertEqual(run("check-comments.py", d)[0], 0)

    def test_ratchet(self):
        d = project({"c.gd": COMMENTS})
        self.assertEqual(run("check-comments.py", "--init", d)[0], 0)
        self.assertEqual(run("check-comments.py", d)[0], 0)
        with open(os.path.join(d, "c.gd"), "a") as fh:
            fh.write("# ====\n")
        self.assertEqual(run("check-comments.py", d)[0], 1)


class Logging(unittest.TestCase):
    BAD = 'const CHANNEL := "x"\nfunc f():\n\tpush_warning("w")\n'
    GOOD = 'const CHANNEL := "x"\nfunc f():\n\tGSLog.info(CHANNEL, "ok")\n\t# push_warning("no")\n'

    def test_bad_fails_and_clean_passes(self):
        code, out = run("check-logging.py", project({"a.gd": self.BAD}))
        self.assertEqual(code, 1)
        self.assertIn("channel_silent", out)
        self.assertIn("push_warning", out)
        self.assertEqual(run("check-logging.py", project({"a.gd": self.GOOD}))[0], 0)

    def test_ratchet(self):
        d = project({"a.gd": self.BAD})
        self.assertEqual(run("check-logging.py", "--init", d)[0], 0)
        self.assertEqual(run("check-logging.py", d)[0], 0)
        with open(os.path.join(d, "a.gd"), "a") as fh:
            fh.write("\tpush_warning(\"again\")\n")
        self.assertEqual(run("check-logging.py", d)[0], 1)


class MarkdownWrap(unittest.TestCase):
    BAD = "# T\n\nfirst line of a paragraph\nsecond line of it\n\nok single line\n"
    GOOD = ("---\na: b\nc: d\n---\n# T\n\none line\n\n- item one\n  continues\n- item two\n\n"
            "| a | b |\n| - | - |\n\n```\ncode one\ncode two\n```\n")

    def test_bad_fails_and_clean_passes(self):
        code, out = run("check-markdown-wrap.py", project({"a.md": self.BAD}))
        self.assertEqual(code, 1)
        self.assertIn("a.md::hard_wrap 1", out)
        self.assertEqual(run("check-markdown-wrap.py", project({"a.md": self.GOOD}))[0], 0)

    def test_ratchet(self):
        d = project({"a.md": self.BAD})
        self.assertEqual(run("check-markdown-wrap.py", "--init", d)[0], 0)
        self.assertEqual(run("check-markdown-wrap.py", d)[0], 0)
        with open(os.path.join(d, "a.md"), "a") as fh:
            fh.write("\nanother\nwrapped one\n")
        self.assertEqual(run("check-markdown-wrap.py", d)[0], 1)


class SuiteChecks(unittest.TestCase):
    SUITE = "const CHECKS := 10\nfunc _ready():\n\t_report(CHECKS + 1)\n"

    def tree(self, total):
        return project({"examples/s.gd": self.SUITE,
                        ".godot/test-logs/s.log": "ok\n\n%d passed, 0 failed\n" % total})

    def test_drift_fails_and_match_passes(self):
        code, out = run("check-suite-checks.py", self.tree(13))
        self.assertEqual(code, 1)
        self.assertIn("s.gd::checks_drift 2", out)
        self.assertEqual(run("check-suite-checks.py", self.tree(11))[0], 0)

    def test_no_log_is_skipped(self):
        self.assertEqual(run("check-suite-checks.py", project({"examples/s.gd": self.SUITE}))[0], 0)

    def test_ratchet(self):
        d = self.tree(13)
        self.assertEqual(run("check-suite-checks.py", "--init", d)[0], 0)
        self.assertEqual(run("check-suite-checks.py", d)[0], 0)
        with open(os.path.join(d, ".godot/test-logs/s.log"), "a") as fh:
            fh.write("20 passed, 0 failed\n")
        self.assertEqual(run("check-suite-checks.py", d)[0], 1)


class Generated(unittest.TestCase):
    def test_drift(self):
        d = project({"out.txt": "old\n", "ci/generated.tsv": "out.txt\techo new > out.txt\n"})
        code, out = run("check-generated.py", d)
        self.assertEqual(code, 1)
        self.assertIn("out.txt", out)
        self.assertEqual(open(os.path.join(d, "out.txt")).read(), "old\n")  # restored
        self.assertEqual(run("check-generated.py", "--init", d)[0], 0)  # debt is accepted
        self.assertEqual(run("check-generated.py", d)[0], 0)

    def test_in_sync_and_no_list(self):
        d = project({"out.txt": "same\n", "ci/generated.tsv": "out.txt\techo same > out.txt\n"})
        self.assertEqual(run("check-generated.py", d)[0], 0)
        self.assertEqual(run("check-generated.py", project({"a.gd": ""}))[0], 0)

    def test_failing_generator(self):
        d = project({"out.txt": "x\n", "ci/generated.tsv": "out.txt\tfalse\n"})
        self.assertEqual(run("check-generated.py", d)[0], 1)


class WebSize(unittest.TestCase):
    def test_budget(self):
        d = project({"build/a.wasm": "x" * 100, "build/b.pck": "y" * 10,
                     "ci/web-budget.tsv": "# f\tmax\nbuild/a.wasm\t50\nbuild/b.pck\t50\nbuild/none\t1\n"})
        code, out = run("check-web-size.py", d)
        self.assertEqual(code, 1)
        self.assertIn("build/a.wasm 100", out)
        self.assertNotIn("b.pck", out)
        self.assertEqual(run("check-web-size.py", "--init", d)[0], 0)
        self.assertEqual(run("check-web-size.py", d)[0], 0)
        with open(os.path.join(d, "build/a.wasm"), "w") as fh:
            fh.write("x" * 120)
        self.assertEqual(run("check-web-size.py", d)[0], 1)

    def test_no_list(self):
        self.assertEqual(run("check-web-size.py", project({"a.gd": ""}))[0], 0)


class CrossWrapper(unittest.TestCase):
    def test_prints_clusters_and_never_fails(self):
        a = project({"a.gd": "func f():\n" + BLOCK})
        b = project({"z.gd": "func f():\n" + BLOCK})
        r = subprocess.run(["bash", os.path.join(S, "duplication-cross.sh"), "--top", "3", a, b],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("1 span repositories", r.stdout)
        self.assertIn("lines x2", r.stdout)

class Trend(unittest.TestCase):
    REPORT = "repo size hazards lines comment%%\na %d %d 1000 10.0%%\nb 0 0 1000 20.0%%\nduplication (cross): %d clusters\n"

    def go(self, hist, report, *extra):
        r = subprocess.run([sys.executable, os.path.join(S, "efficiency-trend.py"), "--history", hist, *extra],
                           input=report, capture_output=True, text=True)
        return r.returncode, r.stdout

    def test_regression_fails_strict(self):
        hist = os.path.join(tempfile.mkdtemp(), "h.jsonl")
        self.assertEqual(self.go(hist, self.REPORT % (2, 1, 3), "--strict")[0], 0)
        code, out = self.go(hist, self.REPORT % (2, 1, 3), "--strict")
        self.assertEqual(code, 0)
        self.assertIn("comment_pct   15.0", out)
        code, out = self.go(hist, self.REPORT % (3, 1, 3), "--strict")  # the deliberately bad run
        self.assertEqual(code, 1)
        self.assertIn("REGRESSED: size", out)
        self.assertEqual(self.go(hist, self.REPORT % (1, 0, 2), "--strict")[0], 0)  # shrinking is fine

    def test_empty_report(self):
        self.assertEqual(self.go(os.path.join(tempfile.mkdtemp(), "h"), "nothing\n")[0], 2)


class GateSelfTest(unittest.TestCase):
    """The done-when: a clean baselined project stays green, then a deliberately added
    duplicate fails the duplication gate and a per-frame allocation fails the hazard gate."""

    def clean(self):
        d = project({"a.gd": "extends Node\nfunc _process(delta):\n\tpass\n", "b.gd": "func f():\n" + BLOCK})
        for s in ("check-duplication.py", "check-frame-hazards.py", "check-size.py"):
            self.assertEqual(run(s, "--init", d)[0], 0)
            self.assertEqual(run(s, d)[0], 0)
        return d

    def test_added_duplicate_fails(self):
        d = self.clean()
        with open(os.path.join(d, "dup.gd"), "w") as fh:
            fh.write("func copy():\n" + BLOCK)
        self.assertEqual(run("check-duplication.py", d)[0], 1)

    def test_added_per_frame_allocation_fails(self):
        d = self.clean()
        with open(os.path.join(d, "a.gd"), "w") as fh:
            fh.write("extends Node\nfunc _process(delta):\n\tvar tmp = []\n\tvar n = get_node(\"X\")\n")
        code, out = run("check-frame-hazards.py", d)
        self.assertEqual(code, 1)
        self.assertIn("alloc_array", out)


class PerfSmokePin(unittest.TestCase):
    """perf-smoke.sh reads the budget's scene and env, so every host loads the same map."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        open(os.path.join(self.dir, "project.godot"), "w").write('run/main_scene="res://main.tscn"\n')
        self.fake = os.path.join(self.dir, "fake-godot")
        open(self.fake, "w").write(
            "#!/bin/sh\n"
            'echo "ARGS $*" > "$PWD/seen"; echo "PIN=$PIN" >> "$PWD/seen"\n'
            'echo \'PERF_SMOKE {"scene":"\'"$7"\'","load_ms":1,"frame_ms":1,"nodes":10,"mem_mb":1}\'\n')
        os.chmod(self.fake, 0o755)
        self.budget = os.path.join(self.dir, "ci", "perf", "smoke.json")

    def smoke(self, *args):
        r = subprocess.run(["bash", os.path.join(S, "perf-smoke.sh"), *args, self.dir], capture_output=True,
                           text=True, env={**os.environ, "GODOT": self.fake})
        code, out = r.returncode, r.stdout + r.stderr
        return code, out, open(os.path.join(self.dir, "seen")).read()

    def test_init_records_env_and_check_reuses_it(self):
        code, out, seen = self.smoke("--init", "--scene", "res://m.tscn", "--env", "PIN=snow")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.load(open(self.budget))["env"], {"PIN": "snow"})
        code, out, seen = self.smoke()  # no flags: scene and env come from the budget
        self.assertEqual(code, 0, out)
        self.assertIn("res://m.tscn", seen)
        self.assertIn("PIN=snow", seen)

    def test_old_budget_without_pins_uses_main_scene(self):
        os.makedirs(os.path.dirname(self.budget))
        json.dump({"scene": "", "load_ms": 5, "frame_ms": 5, "nodes": 50, "mem_mb": 5}, open(self.budget, "w"))
        code, out, seen = self.smoke()
        self.assertEqual(code, 0, out)
        self.assertIn("res://main.tscn", seen)
        self.assertIn("PIN=\n", seen)


class PerfBudget(unittest.TestCase):
    RES = '{"scene":"res://m.tscn","load_ms":1000,"frame_ms":2,"nodes":%d,"mem_mb":100}'

    def go(self, mode, path, res):
        return run("perf-budget.py", mode, path, "20", res)

    def test_ratchet(self):
        path = os.path.join(tempfile.mkdtemp(), "ci", "perf", "smoke.json")
        self.assertEqual(self.go("init", path, self.RES % 1000)[0], 0)
        self.assertEqual(self.go("init", path, self.RES % 1000)[0], 1)  # never overwrites
        self.assertEqual(self.go("check", path, self.RES % 1190)[0], 0)  # inside 20%
        code, out = self.go("check", path, self.RES % 1300)  # the deliberate regression
        self.assertEqual(code, 1)
        self.assertIn("REGRESSED nodes", out)
        self.assertEqual(self.go("update", path, self.RES % 900)[0], 0)
        self.assertEqual(self.go("check", path, self.RES % 1100)[0], 1)  # budget fell to 900
        self.assertEqual(self.go("update", path, self.RES % 2000)[0], 1)  # and never rises

    def test_timings_compare_only_on_their_host(self):
        path = os.path.join(tempfile.mkdtemp(), "ci", "perf", "smoke.json")
        slow = '{"scene":"res://m.tscn","load_ms":9000,"frame_ms":20,"nodes":1000,"mem_mb":100}'
        os.environ["PERF_HOST"] = "box-a"
        try:
            self.assertEqual(self.go("init", path, self.RES % 1000)[0], 0)
            self.assertEqual(self.go("check", path, slow)[0], 1)  # same host: a slower load fails
            os.environ["PERF_HOST"] = "box-b"
            code, out = self.go("check", path, slow)
            self.assertEqual(code, 0, out)  # another host's timings are shown, not compared
            self.assertIn("not compared", out)
            self.assertEqual(self.go("check", path, self.RES % 1300)[0], 1)  # counts still are
        finally:
            del os.environ["PERF_HOST"]


GDP_HOT = "hot*.gd\n"
GDP = """var loose = 1
var fine := 2
var list: Array = []

func _ready():
\tvar a = $Child
\tprint("ready")

func tick(delta, n: int) -> void:
\tvar kids = get_node("Kids")
\tvar d := {"a": 1}
\tvar s := "n=%d" % n
\tif debug_log:
\t\tprint("guarded")
\tif has_method(&"x"):
\t\tcall("x")
\tvar q := PhysicsRayQueryParameters3D.create(Vector3.ZERO, Vector3.ONE)
\tvar w := get_world_3d().direct_space_state
\tfor i in n:
\t\tchanged.emit(i)
\tprint("ok")  # perf-lint: allow string_build once a match
\tvar hit: Dictionary = {}
\tvar normal: Vector3 = hit.get("normal", Vector3.ZERO)
\tvar named: Variant = self.get("normal")

func _process(delta: float) -> void:
\tpass
"""


class GdPerf(unittest.TestCase):
    def test_opt_in(self):
        d = project({"hot_a.gd": GDP})
        out = run("check-gd-perf.py", d)[1]
        self.assertNotIn("FAIL gd-perf:", out)  # no hot list: no practices scanned

    def test_kinds(self):
        d = project({"hot_a.gd": GDP, "cold_b.gd": GDP, "ci/efficiency/gd-perf-hot.txt": GDP_HOT})
        code, out = run("check-gd-perf.py", d)
        self.assertEqual(code, 1)
        for k, n in (("tick::untyped_param", 1), ("tick::untyped_var", 1),
                     ("tick::node_lookup", 1), ("tick::alloc", 3), ("tick::string_build", 1),
                     ("tick::dynamic_call", 3), ("tick::singleton_lookup", 1), ("tick::emit_in_loop", 1),
                     ("_process::empty_process", 1)):
            self.assertIn("hot_a.gd::%s %d " % (k, n), out)
        self.assertNotIn("_ready::", out)  # _ready is cold: nothing is counted there
        self.assertNotIn("<members>::", out)  # declarations run once
        self.assertNotIn("FAIL gd-perf: cold_b.gd", out)
        self.assertNotIn("_process::untyped_param", out)
        with open(os.path.join(d, "ci/efficiency/gd-perf-hot.txt"), "a") as fh:
            fh.write("cold+: tick\n")
        out = run("check-gd-perf.py", d)[1]
        self.assertNotIn("tick::", out)  # named cold

    def test_empty_callable_is_no_dynamic_call(self):
        d = project({"hot_a.gd": "func tick() -> void:\n\tvar a := Callable()\n\tvar b := Callable(self, \"x\")\n",
                     "ci/efficiency/gd-perf-hot.txt": GDP_HOT})
        self.assertIn("hot_a.gd::tick::dynamic_call 1 ", run("check-gd-perf.py", d)[1])

    def test_baseline(self):
        d = project({"hot_a.gd": GDP, "ci/efficiency/gd-perf-hot.txt": GDP_HOT})
        run("check-gd-perf.py", "--init-native", d)
        self.assertEqual(run("check-gd-perf.py", "--init", d)[0], 0)
        self.assertEqual(run("check-gd-perf.py", d)[0], 0)
        with open(os.path.join(d, "hot_a.gd"), "a") as fh:
            fh.write("\nfunc more_tick(x) -> void:\n\tvar t := str(x)\n")
        code, out = run("check-gd-perf.py", d)
        self.assertEqual(code, 1)
        self.assertIn("more_tick::string_build", out)

    def _game_with_addon(self, game_hot):
        """A game repository whose addons/gs_x links into a separate addon repository."""
        addon = project({"addons/gs_x/hot_x.gd": GDP, "ci/efficiency/gd-perf-hot.txt": "addons/gs_x/hot*.gd\n"})
        subprocess.run(["git", "init", "-q", addon], check=True)
        subprocess.run(["git", "-C", addon, "add", "."], check=True)
        game = project({"hot_g.gd": "func tick() -> void:\n\tpass\n", "ci/efficiency/gd-perf-hot.txt": game_hot})
        subprocess.run(["git", "init", "-q", game], check=True)
        subprocess.run(["git", "-C", game, "add", "."], check=True)
        os.makedirs(os.path.join(game, "addons"))
        os.symlink(os.path.join(addon, "addons/gs_x"), os.path.join(game, "addons/gs_x"))
        for repo in (game, addon):
            run("check-gd-perf.py", "--init-native", "--no-addons", repo)
        return game, addon

    def test_linked_addon_own_hot_list(self):
        game, addon = self._game_with_addon("hot*.gd\n")
        self.assertEqual(run("check-gd-perf.py", game)[0], 0)  # no `addons: linked`: the links are not read
        with open(os.path.join(game, "ci/efficiency/gd-perf-hot.txt"), "a") as fh:
            fh.write("addons: linked\n")
        code, out = run("check-gd-perf.py", game)
        self.assertEqual(code, 1)
        self.assertIn("FAIL gd-perf %s: addons/gs_x/hot_x.gd::tick::alloc" % os.path.basename(addon), out)
        self.assertEqual(run("check-gd-perf.py", "--no-addons", game)[0], 0)
        self.assertEqual(run("check-gd-perf.py", "--init", addon)[0], 0)  # the addon's own ratchet
        self.assertEqual(run("check-gd-perf.py", game)[0], 0)
        with open(os.path.join(addon, "addons/gs_x/hot_x.gd"), "a") as fh:
            fh.write("\nfunc more_tick(x) -> void:\n\tvar t := str(x)\n")
        code, out = run("check-gd-perf.py", game)
        self.assertEqual(code, 1)
        self.assertIn("more_tick::string_build", out)
        tsv = os.path.join(addon, "ci/efficiency/gd-perf.tsv")
        before = os.stat(tsv).st_mtime_ns
        run("check-gd-perf.py", "--update", game)
        self.assertEqual(os.stat(tsv).st_mtime_ns, before)  # never written from the game

    def test_game_lists_addon_paths(self):
        game, _ = self._game_with_addon("hot*.gd\naddons/gs_x/hot_x.gd\n")
        code, out = run("check-gd-perf.py", game)
        self.assertEqual(code, 1)
        self.assertIn("FAIL gd-perf addons/: addons/gs_x/hot_x.gd::tick::node_lookup", out)
        self.assertNotIn("hot_g.gd", out)
        code, out = run("check-gd-perf.py", "--init", game)  # own baseline is written; addons/ one too
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(game, "ci/efficiency/gd-perf-addons.tsv")))
        self.assertEqual(run("check-gd-perf.py", "--init", game)[0], 0)  # both kept
        self.assertEqual(run("check-gd-perf.py", game)[0], 0)
        with open(os.path.join(game, "addons/gs_x/hot_x.gd"), "a") as fh:
            fh.write("\nfunc more_tick(x) -> void:\n\tvar t := str(x)\n")
        code, out = run("check-gd-perf.py", game)
        self.assertEqual(code, 1)
        self.assertIn("FAIL gd-perf addons/: addons/gs_x/hot_x.gd::more_tick::string_build", out)


HOT_GD = """func _physics_process(delta: float) -> void:
\t_move(delta)

func _move(d: float) -> void:
\tposition.x += d

func open_menu() -> void:
\tvisible = true
"""


class GdHotNative(unittest.TestCase):
    def append(self, d, rel, text):
        with open(os.path.join(d, rel), "a") as fh:
            fh.write(text)

    def opted_in(self, files):
        d = project(files)
        code, out = run("check-gd-perf.py", "--init-native", d)
        self.assertEqual(code, 0, out)
        return d

    def test_on_without_a_baseline(self):
        d = project({"a.gd": HOT_GD})
        code, out = run("check-gd-perf.py", d)
        self.assertEqual(code, 1)
        self.assertIn("a.gd::_move::hot_gdscript 1 lines (baseline none)", out)
        self.assertFalse(os.path.exists(os.path.join(d, "ci/efficiency/gd-hot-native.tsv")))

    def test_calls_into_other_files(self):
        d = self.opted_in({"a.gd": "func tick() -> void:\n\tpass\n\tother.far_move()\n", "b.gd": ""})
        self.append(d, "b.gd", "func far_move() -> void:\n\tvisible = true\n")
        self.assertIn("b.gd::far_move::unported_gdscript 1 lines (baseline none)", run("check-gd-perf.py", d)[1])

    def test_new_and_grown_tick_code_fails(self):
        d = self.opted_in({"a.gd": HOT_GD})
        self.assertEqual(run("check-gd-perf.py", d)[0], 0)  # existing code is baselined
        self.append(d, "a.gd", "\nfunc settings() -> void:\n\tvisible = false\n")
        self.assertEqual(run("check-gd-perf.py", d)[0], 0)  # not reachable from a tick
        self.append(d, "a.gd", "\nfunc aim_tick() -> void:\n\trotation.y = 1.0\n")
        code, out = run("check-gd-perf.py", d)
        self.assertEqual(code, 1)
        self.assertIn("FAIL gd-native: a.gd::aim_tick::hot_gdscript 1 lines (baseline none)", out)
        self.assertNotIn("_move", out)
        self.assertNotEqual(run("check-gd-perf.py", "--update", d)[0], 0)  # never added by --update
        d = self.opted_in({"a.gd": HOT_GD})
        with open(os.path.join(d, "a.gd"), "w") as fh:
            fh.write(HOT_GD.replace("position.x += d", "position.x += d\n\tposition.y += d"))
        self.assertIn("a.gd::_move::hot_gdscript 2 lines (baseline 1)", run("check-gd-perf.py", d)[1])

    def test_markers(self):
        d = self.opted_in({"a.gd": HOT_GD})
        body = "func %s_tick() -> void:\n\trotation.y = 1.0\n"
        self.append(d, "a.gd", "\n# native-twin: GSSimAim.step\nfunc a_tick() -> void:\n\t_native.step()\n")
        self.append(d, "a.gd", "\n## Aim.\n# hot-script: rules round end\n@warning_ignore(\"x\")\n" + body % "b")
        self.assertEqual(run("check-gd-perf.py", d)[0], 0)
        self.append(d, "a.gd", "\n# hot-script: it is fine\n" + body % "c")  # no category
        self.append(d, "a.gd", "\n# native-twin: GSSimAim.step\n" + body % "e")  # does not call step
        self.append(d, "a.gd", "\n# native-twin: GSSimAim.step\nfunc f_tick() -> void:\n\tfor p in ps:\n\t\t_native.step(p)\n")
        code, out = run("check-gd-perf.py", d)
        self.assertEqual(code, 1)
        for name in ("c_tick", "e_tick", "f_tick"):
            self.assertIn("a.gd::%s::unported_gdscript" % name, out)
        self.assertNotIn("a_tick::", out)
        self.assertNotIn("b_tick::", out)

    def test_loop_markers(self):
        caller = "func tick() -> void:\n\tpass\n\tzq.a_load()\n\tzq.b_load()\n"
        d = self.opted_in({"zq.gd": "", "b.gd": caller})
        loop = "\nfunc %s() -> void:\n\tfor p in ps:\n\t\tp.visible = true\n"
        plain = "\n# hot-script: rules map load."
        warned = plain + " Per-tick work here: WRITE IT IN RUST."
        self.append(d, "zq.gd", warned + loop % "a_load" + plain + loop % "b_load" + warned + loop % "c_tick")
        out = run("check-gd-perf.py", d)[1]
        self.assertNotIn("a_load::", out)
        for name in ("b_load", "c_tick"):  # no sentence; a tick name
            self.assertIn("zq.gd::%s::unported_gdscript" % name, out)

    def test_warned_loops_by_how_they_are_started(self):
        note = "\n# hot-script: rules map load. Per-tick work here: WRITE IT IN RUST.\n"
        loop = "func %s() -> void:\n\tfor p in ps:\n\t\tp.visible = true\n"
        names = ("_per_frame", "_once", "_handed", "_draw", "zq_tick")
        out = self.strict({"a.gd": ""}, "a.gd", """var _n := GSSimAim.new()
func setup() -> void:
\tget_tree().process_frame.connect(_per_frame)
\tget_tree().process_frame.connect(_once, CONNECT_ONE_SHOT)
\t_n.bind(_handed)
""" + "".join(note + loop % n for n in names))
        for name in ("_per_frame", "_draw", "zq_tick"):  # every tick or frame: no marker excuses the loop
            self.assertIn("a.gd::%s::unported_gdscript" % name, out)
        for name in ("_once", "_handed"):
            self.assertNotIn("a.gd::%s::" % name, out)

    def test_hot_list_hud_and_tools(self):
        with open(os.path.join(S, "data", "rust-calls.txt"), encoding="utf-8") as fh:
            called = next(n for n in (ln.strip() for ln in fh)
                          if n.startswith("get_") and not n.endswith(("_tick", "_step")))
        d = self.opted_in({"hot_a.gd": "", "ci/efficiency/gd-perf-hot.txt": "hot*.gd\n"})
        files = ("hot_a.gd", "b.gd", "hot_hud.gd", "tools/hot_t.gd")
        body = "".join("func %s() -> void:\n\tvisible = true\n\n" % n for n in ("_on_hit", "zq_load", called))
        for rel in files:
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            self.append(d, rel, body)
        out = run("check-gd-perf.py", d)[1]
        self.assertIn("gd-native: hot_a.gd::%s::hot_gdscript" % called, out)  # hot file: what Rust calls by name
        for name in ("zq_load", "_on_hit"):
            self.assertNotIn(name, out)
        for rel in files[1:]:
            self.assertNotIn("%s::%s::hot_gdscript" % (rel, called), out)

    def test_baselined_debt_of_a_hot_file_stays_counted(self):
        d = project({"hot_a.gd": "func zq_load() -> void:\n\tvisible = true\n",
                     "b.gd": "func tick() -> void:\n\tpass\n\tzq.zq_load()\n",
                     "ci/efficiency/gd-perf-hot.txt": "hot*.gd\n",
                     "ci/efficiency/gd-hot-native.tsv": "hot_a.gd::zq_load::hot_gdscript\t1\n",
                     "ci/efficiency/gd-hot-strict.tsv": ""})
        self.assertNotIn("zq_load::unported_gdscript", run("check-gd-perf.py", d)[1])

    def test_override_of_a_hook(self):
        with open(os.path.join(S, "data", "rust-hooks.txt"), encoding="utf-8") as fh:
            script, hook = next(ln.split() for ln in fh if ln.startswith("gs_net_interest.gd\t_evaluate_into"))
        out = self.strict({"a.gd": 'extends "res://addons/zq/%s"\n' % script}, "a.gd",
                          "\nfunc %s() -> void:\n\tvisible = true\n" % hook)
        self.assertIn("a.gd::%s::" % hook, out)

    def strict(self, files, rel, text):
        """What the strict ratchet says once `text` is added to an opted-in project."""
        d = self.opted_in(files)
        self.append(d, rel, text)
        return run("check-gd-perf.py", d)[1]

    def test_handed_to_rust(self):
        out = self.strict({"a.gd": ""}, "a.gd", """var _n := GSSimAim.new()
func setup() -> void:
\t_n.bind(_build_pose)
\t_n.bind(Callable(self, "_on_named"))
\tget_tree().process_frame.connect(_on_frame)
\tpressed.connect(_on_pressed)

func _build_pose() -> void:
\tvisible = true

func _on_named() -> void:
\tvisible = true

func _on_frame() -> void:
\tvisible = true

func _on_pressed() -> void:
\tvisible = true
""")
        for name in ("_build_pose", "_on_named", "_on_frame"):
            self.assertIn("a.gd::%s::unported_gdscript 1 lines" % name, out)
        self.assertNotIn("_on_pressed", out)  # an event, whatever connects it

    def test_callable_slots(self):
        text = """func setup(o) -> void:
\to.%s = _on_step
\to.%s = func(d):
\t\tvisible = true

func _on_step() -> void:
\tvisible = true
"""
        out = self.strict({"a.gd": ""}, "a.gd", text % ("post_move_fn", "post_move_fn"))  # in rust-slots.txt
        self.assertIn("a.gd::_on_step::unported_gdscript", out)
        self.assertIn("a.gd::post_move_fn=lambda::unported_gdscript", out)
        self.assertNotIn("unported", self.strict({"a.gd": ""}, "a.gd", text % ("zq_fn", "zq_fn")))
        caller = "func tick() -> void:\n\tpass\n\tzq_fn.call()\n"  # hot script calls the slot
        self.assertIn("a.gd::_on_step::unported_gdscript",
                      self.strict({"a.gd": "", "b.gd": caller}, "a.gd", text % ("zq_fn", "zq_fn")))

    def test_bodies_the_line_scan_missed(self):
        out = self.strict({"a.gd": ""}, "a.gd", """func _draw() -> void: queue_redraw()

func far_tick(
\ta: int,
) -> void:
\tposition.x = a
""")
        self.assertIn("a.gd::_draw::unported_gdscript 1 lines", out)
        self.assertIn("a.gd::far_tick::hot_gdscript 1 lines", out)

    def test_traced_function(self):
        # The list may be empty (nothing hot is left in GDScript), so the gate is run from a copy with one row of its own.
        rel, name = "zq.gd", "_on_zq"
        with tempfile.TemporaryDirectory() as tmp:
            gate = os.path.join(tmp, "scripts")
            shutil.copytree(S, gate)
            with open(os.path.join(gate, "data", "tick-functions.tsv"), "a", encoding="utf-8") as fh:
                fh.write("%s\t%s\ttick\n" % (rel, name))
            body = "func %s() -> void:\n\tvisible = true\n" % name
            for text in (body, "# hot-script: rules round end\n" + body):
                d = self.opted_in({rel: ""})
                self.append(d, rel, text)
                r = subprocess.run([sys.executable, os.path.join(gate, "check-gd-perf.py"), d],
                                   capture_output=True, text=True)
                out = r.stdout + r.stderr
                self.assertIn("%s::%s::unported_gdscript 1 lines" % (rel, name), out)

    def test_engine_tick_only_forwards(self):
        body = "%sfunc _process(d: float) -> void:\n%s\t_n.step(d)\n"
        note = "# native-twin: GSSimAim.step\n"
        warn = note + "# DO NOT WRITE ANY CODE HERE, WRITE IT IN RUST.\n"
        guard = "\tif _n == null:\n\t\treturn\n"
        self.assertNotIn("_process::", self.strict({"a.gd": ""}, "a.gd", body % (warn, guard)))
        self.assertIn("_process::", self.strict({"a.gd": ""}, "a.gd", body % (note, guard)))
        self.assertIn("_process::", self.strict({"a.gd": ""}, "a.gd", body % (warn, "\tvisible = true\n")))


class TextureMemory(unittest.TestCase):
    @staticmethod
    def png_header(w, h, color_type):
        import struct
        return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBB", w, h, 8, color_type) + b"\0" * 7

    def make(self, mode, side=4096):
        d = project({"assets/a.png.import": '[remap]\nimporter="texture"\n[params]\ncompress/mode=%d\nmipmaps/generate=false\n' % mode,
                     "addons/x/b.png.import": '[remap]\nimporter="texture"\n[params]\ncompress/mode=%d\n' % mode})
        for rel in ("assets/a.png", "addons/x/b.png"):
            with open(os.path.join(d, rel), "wb") as fh:
                fh.write(self.png_header(side, side, 2))
        return d

    def test_lossless_large_texture_fails(self):
        rc, out = run("check-texture-memory.py", self.make(0))
        self.assertEqual(rc, 1, out)
        self.assertIn("assets/a.png 49152", out)

    def test_addon_texture_is_scanned(self):
        # fc-weapons keeps its model textures under addons/fc_weapons: 43 lossless 2048 px maps held 700 MB of VRAM unseen (2026-12-11).
        rc, out = run("check-texture-memory.py", self.make(0))
        self.assertIn("addons/x/b.png 49152", out)

    def test_vram_compressed_or_small_passes(self):
        self.assertEqual(run("check-texture-memory.py", self.make(2))[0], 0)
        self.assertEqual(run("check-texture-memory.py", self.make(0, side=1024))[0], 0)

    def test_vram_audit_apply_converts_and_reports(self):
        d = self.make(0, side=1024)
        rc, out = run("texture-vram-audit.py", "--min-side", "512", "--skip", "^$", d)
        self.assertEqual(rc, 0, out)
        self.assertIn("assets/a.png", out)
        self.assertIn("compress/mode=0", open(os.path.join(d, "assets/a.png.import")).read())
        rc, out = run("texture-vram-audit.py", "--min-side", "512", "--skip", "^$", "--apply", d)
        self.assertEqual(rc, 0, out)
        self.assertIn("compress/mode=2", open(os.path.join(d, "assets/a.png.import")).read())

    def test_baseline_holds_known_entry(self):
        d = self.make(0)
        self.assertEqual(run("check-texture-memory.py", "--init", d)[0], 0)
        self.assertEqual(run("check-texture-memory.py", d)[0], 0)

    def test_untracked_fetched_texture_is_seen(self):
        # A git-ignored fetched 1024 px texture with a lossless .import: git ls-files never lists it.
        d = self.make(2)
        with open(os.path.join(d, "source.lock.json"), "w") as fh:
            fh.write("{}")
        with open(os.path.join(d, "project.godot"), "w") as fh:
            fh.write('[importer_defaults]\n\ntexture={\n"compress/mode": 2,\n"mipmaps/generate": true\n}\n')
        subprocess.run(["git", "init", "-q", d], check=True)
        subprocess.run(["git", "-C", d, "add", "-A"], check=True)
        with open(os.path.join(d, "assets/f.png"), "wb") as fh:
            fh.write(self.png_header(1024, 1024, 2))
        with open(os.path.join(d, "assets/f.png.import"), "w") as fh:
            fh.write('[remap]\nimporter="texture"\n[params]\ncompress/mode=0\n')
        rc, out = run("check-texture-memory.py", d)
        self.assertEqual(rc, 1, out)
        self.assertIn("assets/f.png 3072", out)

    def test_fetching_project_needs_compressed_importer_defaults(self):
        base = '[importer_defaults]\n\ntexture={\n"detect_3d/compress_to": 0%s\n}\n'
        d = project({"source.lock.json": "{}", "project.godot": base % ""})
        rc, out = run("check-texture-memory.py", d)
        self.assertEqual(rc, 1, out)
        self.assertIn("importer_defaults", out)
        with open(os.path.join(d, "project.godot"), "w") as fh:
            fh.write(base % ',\n"compress/mode": 2,\n"mipmaps/generate": true')
        self.assertEqual(run("check-texture-memory.py", d)[0], 0)


class ModelBudget(unittest.TestCase):
    @staticmethod
    def make(tris, surfaces):
        import json, struct
        prim = {"indices": 0, "attributes": {"POSITION": 0}}
        doc = json.dumps({"accessors": [{"count": tris * 3}], "meshes": [{"primitives": [prim]}],
                          "nodes": [{"mesh": 0}] * surfaces}).encode()
        doc += b" " * (-len(doc) % 4)
        d = project({"addons/x/assets/m.glb": ""})
        with open(os.path.join(d, "addons/x/assets/m.glb"), "wb") as fh:
            fh.write(b"glTF" + struct.pack("<II", 2, 20 + len(doc)) + struct.pack("<I", len(doc)) + b"JSON" + doc)
        return d

    def test_within_budget_passes(self):
        rc, out = run("check-texture-memory.py", self.make(1000, 24))
        self.assertEqual(rc, 0, out)

    def test_too_many_surfaces_and_triangles_fail(self):
        rc, out = run("check-texture-memory.py", self.make(1000, 25))
        self.assertEqual(rc, 1, out)
        self.assertIn("surfaces:addons/x/assets/m.glb", out)
        self.assertNotIn("tris:", out)
        rc, out = run("check-texture-memory.py", self.make(61000, 1))  # 61000 triangles on one node
        self.assertEqual(rc, 1, out)
        self.assertIn("tris:addons/x/assets/m.glb", out)

    def test_baseline_holds_then_refuses_growth(self):
        d = self.make(1000, 30)
        self.assertEqual(run("check-texture-memory.py", "--init", d)[0], 0)
        self.assertEqual(run("check-texture-memory.py", d)[0], 0)
        grown = self.make(1000, 31)
        os.replace(os.path.join(grown, "addons/x/assets/m.glb"), os.path.join(d, "addons/x/assets/m.glb"))
        self.assertEqual(run("check-texture-memory.py", d)[0], 1)


if __name__ == "__main__":
    unittest.main()
