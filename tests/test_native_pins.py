"""Fixtures for check-native-pins.py. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "check-native-pins.py")


def write(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(body)


def check(floor, tag, remote=False):
    """gs-x: v1 has no api file, v2 is level 5. The project pins `tag`."""
    d = tempfile.mkdtemp()
    repo = os.path.join(d, "root", "gs-x")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*a):
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *a],
                       check=True, capture_output=True, env=env)

    write(os.path.join(repo, "addons", "gs_x", "plugin.cfg"), "[plugin]\n")
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "1")
    git("tag", "v1")
    write(os.path.join(repo, "addons", "gs_x", "gs_x_api.gd"), "const LEVEL := 5\n")
    git("add", "-A")
    git("commit", "-qm", "2")
    git("tag", "v2")
    raw = os.path.join(d, "raw")
    write(os.path.join(raw, "x", "v9", "addons", "gs_x", "gs_x_api.gd"), "const LEVEL := 9\n")
    project = os.path.join(d, "game")
    write(os.path.join(project, ".gitignore"), "# bootstrap-natives: gs-x %s native/bin\n/addons/gs_x\n/addons/gs_other\n" % tag)
    write(os.path.join(project, "requires.floor.json"), json.dumps({"addons": {"gs_x": floor, "gs_other": 50}}))
    env["GS_RAW_BASE"] = "file://" + raw
    r = subprocess.run(["python3", SCRIPT, project, os.path.join(d, "root")], capture_output=True, text=True, env=env)
    return r.returncode, r.stdout


class NativePins(unittest.TestCase):
    def test_pin_at_floor_passes(self):
        self.assertEqual(check(5, "v2")[0], 0)

    def test_pin_below_floor_fails(self):
        code, out = check(6, "v2")
        self.assertEqual(code, 1)
        self.assertIn("API 5", out)

    def test_tag_before_api_file_is_level_one(self):
        self.assertEqual(check(2, "v1")[0], 1)

    def test_tag_not_checked_out_is_read_remotely(self):
        self.assertEqual(check(9, "v9")[0], 0)
        self.assertEqual(check(10, "v9")[0], 1)

    def test_unpublished_tag_fails(self):
        self.assertEqual(check(3, "v7")[0], 1)

    def test_no_floor_passes(self):
        self.assertEqual(check(0, "v1")[0], 0)

    def test_pre_push_hook_refuses(self):
        hook = open(os.path.join(os.path.dirname(SCRIPT), "owner-identity-hook")).read()
        body = hook[hook.index("check_native_pins() {"):hook.index("\nrc=0\ncase")]
        d = tempfile.mkdtemp()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        write(os.path.join(d, ".gitignore"), "# bootstrap-natives: gs-x v9\n/addons/gs_x\n")
        write(os.path.join(d, "requires.floor.json"), json.dumps({"addons": {"gs_x": 10}}))
        write(os.path.join(d, "raw", "x", "v9", "addons", "gs_x", "gs_x_api.gd"), "const LEVEL := 9\n")
        for a in (["init", "-q"], ["add", ".gitignore", "requires.floor.json"], ["commit", "-qm", "1"]):
            subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *a],
                           check=True, capture_output=True, env=env)
        env.update(GS_RAW_BASE="file://" + os.path.join(d, "raw"), GATE_SCRIPTS=os.path.dirname(os.path.abspath(SCRIPT)),
                   GATE_SIBLINGS=d)
        r = subprocess.run(["sh", "-c", body + "\ncheck_native_pins HEAD 0000000"], cwd=d, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("API 9", r.stderr)
