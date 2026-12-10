"""scripts/check-exec-bits.py: a tracked script run as a command must be 100755 in git.
Run: python3 -m unittest discover -s tests"""
import os, shutil, subprocess, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
CHECK = os.path.join(ROOT, "scripts", "check-exec-bits.py")
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class ExecBits(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d)
        subprocess.run(["git", "init", "-q", self.d], check=True)

    def put(self, path, text, x=False):
        p = os.path.join(self.d, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)
        subprocess.run(["git", "-C", self.d, "add", path], check=True)
        subprocess.run(["git", "-C", self.d, "update-index", "--chmod=" + ("+x" if x else "-x"), path], check=True)

    def check(self):
        r = subprocess.run(["python3", CHECK, self.d], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def test_wrapper_running_a_644_script_fails(self):
        # The 2026-12 shape: HERE is the repo root, the follow-up step runs by path and was 100644.
        self.put("tools/publish.sh", '#!/usr/bin/env bash\nHERE="$(cd "$(dirname "$0")/.." && pwd)"\n'
                 'bash ../x/publish_pack.sh publish\n"$HERE/tools/publish_nightly.sh" "${NA[@]}"\n', x=True)
        self.put("tools/publish_nightly.sh", "#!/usr/bin/env bash\necho hi\n")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("tools/publish.sh:4: runs tools/publish_nightly.sh", out)
        self.assertIn("git update-index --chmod=+x tools/publish_nightly.sh", out)

    def test_executable_or_interpreter_run_or_mentioned_passes(self):
        self.put("tools/a.sh", '#!/bin/sh\n"$HERE/tools/b.sh"\nbash tools/c.sh\npython3 tools/d.py\n'
                 'echo "fetch it (tools/c.sh) first"\n# tools/c.sh is run by hand\n', x=True)
        self.put("tools/b.sh", "#!/bin/sh\n", x=True)
        self.put("tools/c.sh", "#!/bin/sh\n")
        self.put("tools/d.py", "#!/usr/bin/env python3\n")
        rc, out = self.check()
        self.assertEqual(rc, 0, out)

    def test_workflow_run_line_and_array_call(self):
        self.put(".github/workflows/ci.yml", "jobs:\n  a:\n    steps:\n      - run: tools/gate.sh project\n")
        self.put("tools/gate.sh", "#!/bin/sh\n")
        self.put("tools/r.sh", '#!/bin/bash\nshot=(tools/shot.sh --out x)\nheavy -- "${shot[@]}"\n', x=True)
        self.put("tools/shot.sh", "#!/bin/sh\n")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn(".github/workflows/ci.yml:1: runs tools/gate.sh", out)
        self.assertIn("runs tools/shot.sh", out)

    def test_validate_runs_it(self):
        t = open(os.path.join(ROOT, ".github", "workflows", "validate.yml")).read()
        self.assertIn("python3 gs-ci/scripts/check-exec-bits.py project", t)


if __name__ == "__main__":
    unittest.main()
