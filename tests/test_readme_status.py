import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "check-readme-status.py")


def run(text):
    with tempfile.TemporaryDirectory() as d:
        if text is not None:
            open(os.path.join(d, "README.md"), "w").write(text)
        return subprocess.run([sys.executable, SCRIPT, d], capture_output=True, text=True).returncode


class ReadmeStatus(unittest.TestCase):
    def test_last_section_passes(self):
        self.assertEqual(run("Pitch.\n\n## Use\n\nx\n\n## Status\n\nWIP.\n"), 0)

    def test_missing_fails(self):
        self.assertEqual(run("Pitch.\n\n## Use\n"), 1)

    def test_licence_after_passes(self):
        self.assertEqual(run("## Status\n\nx\n\n## Licence\n"), 0)

    def test_other_section_after_fails(self):
        self.assertEqual(run("## Status\n\nx\n\n## Use\n"), 1)

    def test_two_status_fail(self):
        self.assertEqual(run("## Status\n\n## Status\n"), 1)

    def test_heading_in_code_fence_ignored(self):
        self.assertEqual(run("## Status\n\n```\n# comment\n```\n"), 0)

    def test_no_readme_skipped(self):
        self.assertEqual(run(None), 0)


if __name__ == "__main__":
    unittest.main()
