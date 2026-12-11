#!/usr/bin/env python3
"""package.sh stamps build_id.json (commit, version, gs-sim) into the tarball of a game."""
import json, os, subprocess, tarfile, tempfile, unittest

PACKAGE = os.path.join(os.path.dirname(__file__), "..", "scripts", "package.sh")


class StampTest(unittest.TestCase):
    def test_tarball_carries_the_commit(self):
        with tempfile.TemporaryDirectory() as d:
            proj = os.path.join(d, "game")
            os.makedirs(os.path.join(proj, "addons", "gs_sim", "bin"))
            open(os.path.join(proj, "project.godot"), "w").write("config_version=5\n")
            open(os.path.join(proj, "addons", "gs_sim", "bin", ".natives-linux-x86_64"), "w").write("v0.2.44 linux-x86_64\n")
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
            for cmd in (["init", "-q"], ["add", "project.godot"], ["-c", "commit.gpgsign=false", "commit", "-q", "-m", "x", "--no-verify"]):
                subprocess.run(["git", "-C", proj] + cmd, check=True, env=env, capture_output=True)
            head = subprocess.check_output(["git", "-C", proj, "rev-parse", "--short=12", "HEAD"], text=True).strip()
            out = os.path.join(d, "out")
            subprocess.run(["bash", PACKAGE, proj, "v1.2.3", "--out", out], check=True, capture_output=True)
            with tarfile.open(os.path.join(out, "game-1.2.3.tar.gz")) as t:
                stamp = json.load(t.extractfile("game-1.2.3/build_id.json"))
                natives = json.load(t.extractfile("game-1.2.3/natives_id.json"))
            self.assertEqual(stamp["commit"], head)
            self.assertEqual(stamp["version"], "1.2.3")
            self.assertEqual(stamp["gs_sim"], "v0.2.44")
            self.assertEqual(natives["linux-x86_64"], "v0.2.44")


if __name__ == "__main__":
    unittest.main()
