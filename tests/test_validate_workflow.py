"""The validate workflow's opt-in perf input. Run: python3 -m unittest discover -s tests"""
import os
import re
import unittest

W = os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "validate.yml")


class PerfInput(unittest.TestCase):
    def setUp(self):
        self.text = open(W).read()

    def test_input_is_opt_in_boolean(self):
        m = re.search(r"\n {12}perf:\n(.*?)\n {12}\w[\w-]*:\n", self.text, re.S)
        self.assertIsNotNone(m, "no perf input")
        self.assertIn("type: boolean", m.group(1))
        self.assertIn("default: false", m.group(1))

    def test_step_runs_check_mode_only_when_enabled(self):
        m = re.search(r"- name: Perf smoke.*?\n\s+if: ([^\n]+)\n\s+run: ([^\n]+)", self.text, re.S)
        self.assertIsNotNone(m, "no perf step")
        self.assertIn("inputs.perf", m.group(1))
        self.assertIn("scripts/perf-smoke.sh project", m.group(2))
        self.assertNotRegex(m.group(2), r"--(init|update)")


class PackGatesFollowRelease(unittest.TestCase):
    """A caller whose release.yml packs gets the pack gates in CI even without `pack: true` in ci.yml."""

    def step(self):
        import yaml
        doc = yaml.safe_load(open(W))
        for job in doc["jobs"].values():
            for s in job.get("steps", []):
                if s.get("name") == "The pack release would build passes its gates":
                    return s
        self.fail("no pack gates step")

    def run_step(self, pack, release_yml):
        import shutil, subprocess, tempfile
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d)
        os.makedirs(os.path.join(d, "gs-ci", "scripts"))
        stub = os.path.join(d, "gs-ci", "scripts", "pack-gates.sh")
        open(stub, "w").write('#!/bin/sh\necho "gates $*"\n'); os.chmod(stub, 0o755)
        os.makedirs(os.path.join(d, "project", ".github", "workflows"))
        if release_yml is not None:
            open(os.path.join(d, "project", ".github", "workflows", "release.yml"), "w").write(release_yml)
        env = {**os.environ, "PACK": pack, "COMPAT": "true", "PACK_BOOT": "true", "PACK_OWNED": "false",
               "PACK_DENY": "", "PACK_EXCLUDE_DIRS": "", "HOST_LOCK_IN": "", "GITHUB_WORKSPACE": d}
        r = subprocess.run(["bash", "-c", self.step()["run"]], cwd=d, env=env, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def test_step_is_not_gated_on_the_pack_input(self):
        self.assertNotIn("inputs.pack", self.step()["if"])

    def test_release_pack_without_ci_pack_runs_gates_from_release_yml(self):
        rc, out = self.run_step("false", "jobs:\n  r:\n    uses: x/release.yml@v1\n    with:\n      pack: true\n")
        self.assertEqual(rc, 0, out)
        self.assertIn("gates project --no-import --compat advisory --from-release-yml --gs-cloud", out)

    def test_no_release_yml_runs_nothing(self):
        rc, out = self.run_step("false", None)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("gates ", out)

    def test_publisher_gets_the_projects_gs_core(self):
        text = open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "validate.yml")).read()
        step = text.split("The pack release would build passes its gates", 1)[1].split("run: |", 1)[0]
        self.assertIn("GS_CORE: ${{ github.workspace }}/project/addons/gs_core", step)

    def test_pack_input_keeps_the_explicit_inputs(self):
        rc, out = self.run_step("true", None)
        self.assertEqual(rc, 0, out)
        self.assertIn("gates project --no-import --compat advisory --gs-cloud", out)


if __name__ == "__main__":
    unittest.main()
