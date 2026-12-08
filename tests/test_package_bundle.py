"""package-bundle.sh copies each linked addon in at its commit; check-bundle.sh refuses a bundle
that is missing one before any Godot runs. Run: python3 -m unittest discover -s tests

No network and no Godot: the addon clone is a local git repository whose origin names GitHub,
and gs-cloud's Valve guard is a stub that passes.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def git(cwd, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
               GIT_COMMITTER_NAME="fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


class PackageBundle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsci-bundle-")
        self.cloud = os.path.join(self.tmp, "cloud")
        write(os.path.join(self.cloud, "tools", "check_valve_files.py"), "import sys\nsys.exit(0)\n")
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def project(self, repo="org/thing"):
        proj = os.path.join(self.tmp, "game")
        write(os.path.join(proj, "project.godot"), "config_version=5\n")
        write(os.path.join(proj, "main.gd"), "extends Node\n")
        write(os.path.join(proj, ".gitignore"), "/addons/thing\n/.deps/\n")
        os.makedirs(os.path.join(proj, "tools"))
        # A tracked link into the addon, like FC's tools/perf_budget.sh.
        os.symlink("../addons/thing/tools/run.sh", os.path.join(proj, "tools", "run.sh"))
        git(proj, "init", "-q")
        git(proj, "add", "-A")
        git(proj, "commit", "-qm", "game")
        clone = os.path.join(proj, ".deps", repo.split("/")[1])
        write(os.path.join(clone, "addons", "thing", "thing.gd"), "extends Node\n")
        write(os.path.join(clone, "addons", "thing", "tools", "run.sh"), "echo run\n")
        write(os.path.join(clone, "LICENSE"), "\nMIT License\n\nCopyright\n")
        git(clone, "init", "-q")
        git(clone, "add", "-A")
        git(clone, "commit", "-qm", "addon")
        git(clone, "remote", "add", "origin", f"https://x-access-token:SECRET@github.com/{repo}.git")
        os.makedirs(os.path.join(proj, "addons"))
        os.symlink(os.path.relpath(os.path.join(clone, "addons", "thing"), os.path.join(proj, "addons")),
                   os.path.join(proj, "addons", "thing"))
        return proj, git(clone, "rev-parse", "HEAD")

    def build(self, proj):
        subprocess.run([os.path.join(SCRIPTS, "package.sh"), proj, "1.0", "--out", self.out,
                        "--name", "game"], check=True, capture_output=True)
        return subprocess.run([os.path.join(SCRIPTS, "package-bundle.sh"), proj, "1.0", "--out", self.out,
                               "--name", "game", "--gs-cloud", self.cloud], capture_output=True, text=True)

    def test_addon_copied_at_its_commit_without_links_or_token(self):
        proj, sha = self.project()
        r = self.build(proj)
        self.assertEqual(r.returncode, 0, r.stderr)
        z = zipfile.ZipFile(os.path.join(self.out, "game-1.0-bundle.zip"))
        names = z.namelist()
        self.assertIn("game-1.0/addons/thing/thing.gd", names)
        self.assertFalse([n for n in names if "/.git/" in n or "/.deps/" in n], names)
        for info in z.infolist():   # no entry is a symlink (mode 0o120000)
            self.assertNotEqual((info.external_attr >> 16) & 0o170000, 0o120000, info.filename)
        self.assertEqual(z.read("game-1.0/tools/run.sh"), b"echo run\n")
        req = z.read("game-1.0/REQUIRED_ADDONS.md").decode()
        self.assertIn("[org/thing](https://github.com/org/thing)", req)
        self.assertIn(sha[:12], req)
        self.assertIn("MIT License", req)
        self.assertNotIn("SECRET", req)
        self.assertIn("README-FIRST.txt", " ".join(names))
        with open(os.path.join(self.out, "SHA256SUMS")) as f:
            sums = f.read()
        for f in ("game-1.0.tar.gz", "game-1.0-bundle.zip", "game-1.0-bundle.tar.gz"):
            self.assertIn(f, sums)

    def test_zed_repository_is_refused(self):
        proj, _ = self.project(repo="org/zed-things")
        r = self.build(proj)
        self.assertEqual(r.returncode, 1)
        self.assertIn("never published", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, "game-1.0-bundle.zip")))

    def test_gate_refuses_a_bundle_missing_a_declared_addon(self):
        proj, _ = self.project()
        self.assertEqual(self.build(proj).returncode, 0)
        src = os.path.join(self.out, "game-1.0-bundle.zip")
        bad = os.path.join(self.tmp, "bad.zip")
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(bad, "w") as zout:
            for info in zin.infolist():
                if "/addons/thing/" not in info.filename:
                    zout.writestr(info, zin.read(info))
        r = subprocess.run([os.path.join(SCRIPTS, "check-bundle.sh"), bad], capture_output=True, text=True,
                           env=dict(os.environ, GODOT="/nonexistent/godot"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("declared but not bundled: thing", r.stderr)


class ReleaseWiring(unittest.TestCase):
    with open(os.path.join(ROOT, ".github", "workflows", "release.yml")) as f:
        yml = f.read()

    def test_bundle_is_opt_in(self):
        i = self.yml.index("            bundle:")
        block = self.yml[i:self.yml.index("            pack-exclude-dirs:", i)]
        self.assertIn("type: boolean", block)
        self.assertIn("default: false", block)

    def test_gate_runs_before_the_release_exists(self):
        self.assertLess(self.yml.index("gs-ci/scripts/package-bundle.sh"), self.yml.index("check-bundle.sh"))
        self.assertLess(self.yml.index("check-bundle.sh"), self.yml.index("- name: Attach it to the release"))

    def test_addons_resolved_for_a_bundle(self):
        i = self.yml.index("- name: Resolve the addons this project declares")
        self.assertIn("if: inputs.pack || inputs.bundle", self.yml[i:i + 120])


if __name__ == "__main__":
    unittest.main()
