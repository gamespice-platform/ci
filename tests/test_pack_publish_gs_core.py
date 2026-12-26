"""scripts/check-pack-publish.sh gives the gs-cloud checkout the gs_core it needs (FC v0.1.114, ZZ v0.1.55).
Run: python3 -m unittest discover -s tests

A gs-cloud CI checkout has no addons/gs_core (a separate repo, git-ignored), so the publisher CLI died on
'Identifier GSPaths not declared' and the pack was never judged. The stub publisher here behaves the same."""
import os, shutil, subprocess, tempfile, unittest, zipfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
STUB = r'''#!/usr/bin/env bash
HERE="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$HERE/addons/gs_core/core/gs_paths.gd" ] || { echo 'Parse Error: Identifier "GSPaths" not declared'; exit 1; }
src=""; while [ $# -gt 0 ]; do [ "$1" = --source ] && src="$2"; shift; done
[ -f "$src/BAD" ] && { echo "CODE_INVALID: Group rule 'x/*' matches nothing in the pack."; exit 1; }
echo "dry run ok"
'''


class PublishGsCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.cloud = os.path.join(self.tmp, "gs-cloud")
        os.makedirs(os.path.join(self.cloud, "tools"))
        p = os.path.join(self.cloud, "tools", "publish_pack.sh")
        open(p, "w").write(STUB)
        os.chmod(p, 0o755)
        self.core = os.path.join(self.tmp, "project", "addons", "gs_core")
        os.makedirs(os.path.join(self.core, "core"))
        open(os.path.join(self.core, "core", "gs_paths.gd"), "w").write("class_name GSPaths\n")

    def pack(self, bad=False, with_core=False):
        z = os.path.join(self.tmp, "x-pack.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "hi")
            if bad:
                f.writestr("BAD", "")
            if with_core:
                f.writestr("addons/gs_core/core/gs_paths.gd", "class_name GSPaths\n")
        return z

    def run_gate(self, z, core=None):
        env = dict(os.environ)
        env.pop("GS_CORE", None)
        if core:
            env["GS_CORE"] = core
        r = subprocess.run(["bash", os.path.join(ROOT, "scripts", "check-pack-publish.sh"), z, "--gs-cloud", self.cloud],
                           capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_valid_pack_passes_with_the_callers_gs_core(self):
        rc, out = self.run_gate(self.pack(), self.core)
        self.assertEqual(rc, 0, out)

    def test_valid_pack_passes_with_the_packs_own_gs_core(self):
        rc, out = self.run_gate(self.pack(with_core=True))
        self.assertEqual(rc, 0, out)

    def test_invalid_pack_still_fails(self):
        rc, out = self.run_gate(self.pack(bad=True), self.core)
        self.assertEqual(rc, 1, out)
        self.assertIn("refuses", out)

    def test_no_gs_core_anywhere_is_not_judged(self):
        rc, out = self.run_gate(self.pack())
        self.assertEqual(rc, 2, out)

    def test_a_publisher_that_does_not_compile_is_its_own_failure(self):
        p = os.path.join(self.cloud, "tools", "publish_pack.sh")
        open(p, "w").write("#!/usr/bin/env bash\necho 'SCRIPT ERROR: Parse Error: Identifier \"GSPaths\" not declared'; exit 1\n")
        rc, out = self.run_gate(self.pack(), self.core)
        self.assertEqual(rc, 3, out)
        self.assertIn("does not compile", out)

    def test_the_link_is_removed_afterwards(self):
        self.run_gate(self.pack(), self.core)
        self.assertFalse(os.path.lexists(os.path.join(self.cloud, "addons", "gs_core")))

    def test_an_existing_gs_core_is_left_alone(self):
        os.makedirs(os.path.join(self.cloud, "addons"))
        os.symlink(self.core, os.path.join(self.cloud, "addons", "gs_core"))
        rc, out = self.run_gate(self.pack())
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.islink(os.path.join(self.cloud, "addons", "gs_core")))


if __name__ == "__main__":
    unittest.main()
