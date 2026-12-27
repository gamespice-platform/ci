"""check.sh runs the suites with the native libraries the project pins. No network, no Godot:
`godot` is a stub that records whether the library was there when it was started, and the
releases are a file:// directory. Run: python3 -m unittest discover -s tests
"""
import hashlib
import os
import platform
import shutil
import subprocess
import tempfile
import unittest
import zipfile

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
PLAT = "%s-%s" % ("macos" if platform.system() == "Darwin" else "linux",
                  "arm64" if platform.machine() in ("aarch64", "arm64") else "x86_64")
STUB = '''#!/usr/bin/env bash
if [ -s addons/gs_sim/bin/lib.so ]; then echo "$*" >> "$STUB_LOG.lib"; fi
echo "$*" >> "$STUB_LOG"
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class CheckNatives(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsci-check-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = os.path.join(self.tmp, "game")
        self.log = os.path.join(self.tmp, "godot.log")
        self.godot = os.path.join(self.tmp, "godot")
        write(self.godot, STUB)
        os.chmod(self.godot, 0o755)
        write(os.path.join(self.project, "examples", "headless_x.tscn"), "")
        os.makedirs(os.path.join(self.project, "addons"))

    def release(self):
        rel = os.path.join(self.tmp, "gh", "sim", "releases", "download", "v1.0.0")
        os.makedirs(rel)
        z = os.path.join(rel, "gs_sim-1.0.0-%s.zip" % PLAT)
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("addons/gs_sim/bin/lib.so", "lib")
        with open(z, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        write(os.path.join(rel, "SHA256SUMS.natives"), "%s  %s\n" % (digest, os.path.basename(z)))

    def pin(self):
        write(os.path.join(self.project, ".gitignore"), "# bootstrap-natives: gs-sim v1.0.0\n/addons/gs_sim\n")

    def check(self, *args):
        env = dict(os.environ, GODOT=self.godot, STUB_LOG=self.log,
                   GS_NATIVES_BASE="file://" + os.path.join(self.tmp, "gh"))
        return subprocess.run([os.path.join(SCRIPTS, "check.sh"), self.project, *args],
                              capture_output=True, text=True, env=env)

    def calls(self, suffix=""):
        if not os.path.exists(self.log + suffix):
            return []
        with open(self.log + suffix) as f:
            return f.read().splitlines()

    def test_the_pinned_library_is_there_from_the_import_on(self):
        os.makedirs(os.path.join(self.project, "addons", "gs_sim"))
        self.pin()
        self.release()
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls(".lib"), self.calls())
        self.assertIn("res://examples/headless_x.tscn", " ".join(self.calls()))

    def test_a_pin_that_cannot_be_fetched_fails_before_any_suite(self):
        self.pin()
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not be fetched", r.stdout)
        self.assertEqual(self.calls(), [])

    def test_no_pin_and_parse_only_fetch_nothing(self):
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.pin()
        r = self.check("--parse")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls(".lib"), [])

    def test_a_sibling_checkout_is_not_written_into(self):
        sibling = os.path.join(self.tmp, "sibling")
        os.makedirs(sibling)
        os.symlink(sibling, os.path.join(self.project, "addons", "gs_sim"))
        self.pin()
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("links outside the project", r.stdout)
        self.assertEqual(os.listdir(sibling), [])


if __name__ == "__main__":
    unittest.main()
