"""release.yml boots the built pack (scripts/check-pack-boot.sh) after server-compat judged it.
Run: python3 -m unittest discover -s tests

The script's clone and probe steps need the network and an engine, so these tests stub gs-cloud's
tools and clone from local repositories (--siblings)."""
import os, shutil, subprocess, tempfile, unittest, zipfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
SCRIPT = os.path.join(ROOT, "scripts", "check-pack-boot.sh")
yml = open(os.path.join(ROOT, ".github", "workflows", "release.yml")).read()
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def step(name):
    i = yml.index("- name: " + name)
    j = yml.find("            - name:", i + 10)
    return yml[i:j]


class Wiring(unittest.TestCase):
    def test_step_runs_after_compat_and_before_release(self):
        order = [yml.index("- name: " + n) for n in (
            "The pack passes the static artifact gate", "A released server can run this pack",
            "The pack boots on a released server", "Attach it to the release")]
        self.assertEqual(order, sorted(order))

    def test_step_is_gated_and_shares_compat_output(self):
        s = step("The pack boots on a released server")
        self.assertIn("inputs.pack && inputs.server-compat && inputs.pack-boot", s)
        self.assertIn("SERVER_COMPAT_OUT: ${{ runner.temp }}/server-compat", s)
        self.assertIn("SERVER_COMPAT_OUT: ${{ runner.temp }}/server-compat", step("A released server can run this pack"))
        self.assertIn("--gs-cloud", s)

    def test_input_defaults_on(self):
        i = yml.index("            pack-boot:")
        block = yml[i:yml.index("            host-lock:", i)]
        self.assertIn("type: boolean", block)
        self.assertIn("default: true", block)


class Script(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        t = self.tmp
        self.cloud = os.path.join(t, "cloud")
        os.makedirs(os.path.join(self.cloud, "tools"))
        self.compat = os.path.join(t, "compat")
        os.makedirs(self.compat)
        self.sib = os.path.join(t, "sib")
        os.makedirs(self.sib)

    def pack(self, game_yml=True):
        p = os.path.join(self.tmp, "g-pack.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("game.yml" if game_yml else "readme.txt", "x")
        return p

    def stub_cloud(self, publish_rc=0, boot_rc=0):
        with open(os.path.join(self.cloud, "tools", "publish_pack.sh"), "w") as f:
            f.write('#!/bin/bash\nwhile [ $# -gt 0 ]; do [ "$1" = --out ] && mkdir -p "$2"; shift; done\nexit %d\n' % publish_rc)
        with open(os.path.join(self.cloud, "tools", "pack_boot_test.sh"), "w") as f:
            f.write('#!/bin/bash\necho "boot $2" >&2\nexit %d\n' % boot_rc)

    def repo(self, name, tag):
        d = os.path.join(self.sib, name)
        os.makedirs(d)
        env = {**os.environ, **GIT_ENV}
        for c in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"], ["tag", tag]):
            subprocess.run(["git", *c], cwd=d, env=env, check=True)

    def lock(self):
        with open(os.path.join(self.compat, "addons.lock"), "w") as f:
            f.write("# c\ngs-audio\tv1.0.0\n")
        with open(os.path.join(self.compat, "ref"), "w") as f:
            f.write("v9.9.9\n")
        self.repo("gs-server-deploy", "v9.9.9")
        self.repo("gs-audio", "v1.0.0")

    def run_gate(self, pack):
        return subprocess.run(["bash", SCRIPT, pack, "--compat-out", self.compat, "--gs-cloud", self.cloud,
                               "--siblings", self.sib], capture_output=True, text=True)

    def test_no_server_lock_is_a_noted_pass(self):
        self.stub_cloud()
        r = self.run_gate(self.pack())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no server addons.lock", r.stdout)

    def test_pack_without_game_yml_is_not_booted(self):
        self.stub_cloud(boot_rc=1)
        self.lock()
        r = self.run_gate(self.pack(game_yml=False))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_boots(self):
        self.stub_cloud()
        self.lock()
        r = self.run_gate(self.pack())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("boots mounted on gs-server-deploy v9.9.9", r.stdout)

    def test_does_not_boot_fails(self):
        self.stub_cloud(boot_rc=1)
        self.lock()
        r = self.run_gate(self.pack())
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL", r.stdout)

    def test_unjudged_fails_too(self):
        self.stub_cloud(boot_rc=2)
        self.lock()
        self.assertEqual(self.run_gate(self.pack()).returncode, 2)

    def test_failed_dry_run_is_unjudged(self):
        self.stub_cloud(publish_rc=1)
        self.lock()
        self.assertEqual(self.run_gate(self.pack()).returncode, 2)

    def test_missing_addon_tag_is_unjudged(self):
        self.stub_cloud()
        self.lock()
        shutil.rmtree(os.path.join(self.sib, "gs-audio"))
        r = self.run_gate(self.pack())
        self.assertEqual(r.returncode, 2)
        self.assertIn("could not clone gs-audio", r.stderr)


if __name__ == "__main__":
    unittest.main()
