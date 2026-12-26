"""scripts/pack-gates.sh and pre-tag.sh: static gate hard, server-compat advisory or strict.
Run: python3 -m unittest discover -s tests

server-compat.sh needs the network, so each test runs a copy of scripts/ whose server-compat.sh is a stub."""
import os, shutil, subprocess, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
RELEASE_YML = """jobs:
    release:
        uses: x/ci/.github/workflows/release.yml@v1
        with:
            pack: true
            pack-deny: 'tmcdev'
"""


class Gates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.scripts = os.path.join(self.tmp, "scripts")
        shutil.copytree(os.path.join(ROOT, "scripts"), self.scripts, ignore=shutil.ignore_patterns("__pycache__"))

    def stub_compat(self, rc):
        p = os.path.join(self.scripts, "server-compat.sh")
        with open(p, "w") as f:
            f.write('#!/usr/bin/env bash\necho "  FAIL  need level 45, server has 44"\nexit %d\n' % rc)
        os.chmod(p, 0o755)

    def stub_boot(self, rc):
        p = os.path.join(self.scripts, "check-pack-boot.sh")
        with open(p, "w") as f:
            f.write('#!/usr/bin/env bash\necho "boot-stub $*"\nexit %d\n' % rc)
        os.chmod(p, 0o755)
        cloud = os.path.join(self.tmp, "gs-cloud", "tools")
        os.makedirs(cloud, exist_ok=True)
        if not os.path.exists(os.path.join(cloud, "publish_pack.sh")):
            self.stub_publisher(0)
        return os.path.dirname(cloud)

    def stub_publisher(self, rc, say="dry run ok"):
        """gs-cloud tools/publish_pack.sh: refuses to run without --dry-run (a gate never publishes)."""
        cloud = os.path.join(self.tmp, "gs-cloud", "tools")
        os.makedirs(cloud, exist_ok=True)
        p = os.path.join(cloud, "publish_pack.sh")
        with open(p, "w") as f:
            f.write('#!/usr/bin/env bash\ncase " $* " in *" --dry-run "*) ;; *) echo "not a dry run"; exit 9 ;; esac\n'
                    'echo "publisher-stub $*"\necho %r\nexit %d\n' % (say, rc))
        os.chmod(p, 0o755)
        return os.path.dirname(cloud)

    def test_publisher_refusal_fails_every_pack_even_advisory_with_compat_unmet(self):
        # 2026-12: a weapon pack (no game.yml) whose groups.json rule matched nothing passed CI and its
        # release; the publish after the tag was refused. The boot gate never ran (not a game pack).
        self.stub_compat(1)
        cloud = self.stub_publisher(1, "CODE_INVALID: Group rule 'x/*' (group 'g') matches nothing in the pack.")
        g = self.game('{"origin": "https://example.org"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--gs-cloud", cloud)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("publisher-stub --dry-run", out)
        self.assertIn("publisher gate failed", out)

    def test_publisher_gets_the_projects_gs_core_when_the_caller_passes_none(self):
        # 2026-12: callers on an older validate.yml set no GS_CORE, and the publisher did not compile.
        self.stub_compat(0); self.stub_boot(0)
        cloud = self.stub_publisher(0)
        p = os.path.join(cloud, "tools", "publish_pack.sh")
        with open(p, "w") as f:
            f.write('#!/usr/bin/env bash\n[ -f "$(dirname "$0")/../addons/gs_core/marker" ] || '
                    '{ echo "SCRIPT ERROR: Parse Error: GSPaths not declared"; exit 1; }\n')
        g = self.game('{"origin": "https://example.org"}')
        core = os.path.join(g, "addons", "gs_core")
        os.makedirs(core)
        open(os.path.join(core, "marker"), "w").close()
        env = {k: v for k, v in os.environ.items() if k != "GS_CORE"}
        r = subprocess.run([os.path.join(self.scripts, "pack-gates.sh"), g, "--no-import", "--compat", "advisory",
                            "--gs-cloud", cloud], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("publisher gate", r.stdout + r.stderr)

    def test_publisher_not_judged_warns_advisory_errors_strict(self):
        self.stub_compat(0); self.stub_boot(0)
        cloud = self.stub_publisher(1, "godot: not found")
        g = self.game('{"origin": "https://example.org"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--gs-cloud", cloud)
        self.assertEqual(rc, 0, out)
        self.assertIn("::warning::publisher gate could not judge", out)
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "strict", "--gs-cloud", cloud)
        self.assertNotEqual(rc, 0, out)

    def test_release_runs_the_publisher_gate_on_every_pack_before_attaching(self):
        t = open(os.path.join(ROOT, ".github", "workflows", "release.yml")).read()
        i = t.index("gs-ci/scripts/check-pack-publish.sh")
        step = t[t.rindex("- name:", 0, i):i]
        self.assertIn("if: inputs.pack\n", step)
        self.assertLess(i, t.index("- name: A released server can run this pack"))
        self.assertLess(i, t.index("- name: Attach it to the release"))

    def test_boot_gate_fails_a_pack_that_does_not_boot(self):
        self.stub_compat(0); cloud = self.stub_boot(1)
        g = self.game('{"origin": "https://example.org"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--gs-cloud", cloud)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("--compat-out", out)
        self.assertIn("pack boot gate failed", out)

    def test_boot_gate_passes_and_no_boot_skips_it(self):
        self.stub_compat(0); cloud = self.stub_boot(1)
        g = self.game('{"origin": "https://example.org"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--gs-cloud", cloud, "--no-boot")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("boot-stub", out)
        self.stub_boot(0)
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "strict", "--gs-cloud", cloud)
        self.assertEqual(rc, 0, out)
        self.assertIn("boot-stub", out)

    def test_boot_not_judged_is_a_warning_in_advisory_an_error_in_strict(self):
        self.stub_compat(0); cloud = self.stub_boot(2)
        g = self.game('{"origin": "https://example.org"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--gs-cloud", cloud)
        self.assertEqual(rc, 0, out)
        self.assertIn("::warning::pack boot gate could not judge", out)
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "strict", "--gs-cloud", cloud)
        self.assertNotEqual(rc, 0, out)

    def test_boot_skipped_when_compat_unmet_and_strict_needs_gs_cloud(self):
        self.stub_compat(1); cloud = self.stub_boot(1)
        g = self.game()
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--gs-cloud", cloud)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("boot-stub", out)
        self.stub_compat(0)
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "strict")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("without --gs-cloud", out)

    def test_pre_tag_runs_the_boot_gate_from_the_sibling_gs_cloud(self):
        self.stub_compat(0); self.stub_boot(1)
        g = self.game('{"origin": "https://example.org"}')
        godot = os.path.join(self.tmp, "godot"); open(godot, "w").write("#!/bin/sh\nexit 0\n"); os.chmod(godot, 0o755)
        r = subprocess.run([os.path.join(self.scripts, "pre-tag.sh"), g], capture_output=True, text=True, env={**os.environ, "GODOT": godot})
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pack boot gate failed", r.stdout + r.stderr)

    def test_validate_passes_gs_cloud(self):
        t = open(os.path.join(ROOT, ".github", "workflows", "validate.yml")).read()
        self.assertIn('--gs-cloud "$GITHUB_WORKSPACE/gs-cloud"', t)

    def game(self, lock="{}"):
        g = os.path.join(self.tmp, "game-x")
        os.makedirs(os.path.join(g, ".github", "workflows"))
        os.makedirs(os.path.join(g, ".godot", "imported"))
        open(os.path.join(g, "project.godot"), "w").write("config_version=5\n")
        open(os.path.join(g, "content.lock.json"), "w").write(lock)
        open(os.path.join(g, ".github", "workflows", "release.yml"), "w").write(RELEASE_YML)
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        for c in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
            subprocess.run(["git", *c], cwd=g, env=env, check=True)
        return g

    def run_script(self, name, *args):
        r = subprocess.run([os.path.join(self.scripts, name), *args], capture_output=True, text=True,
                           env={**os.environ, "GITHUB_STEP_SUMMARY": os.path.join(self.tmp, "summary")})
        return r.returncode, r.stdout + r.stderr

    def test_clean_lock_passes_with_unmet_compat_advisory(self):
        self.stub_compat(1)
        g = self.game('{"origin": "https://example.org"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--deny", "tmcdev")
        self.assertEqual(rc, 0, out)
        self.assertIn("::warning::server-compat", out)
        self.assertIn("advisory", open(os.path.join(self.tmp, "summary")).read())

    def test_deny_match_fails_even_in_advisory(self):
        self.stub_compat(0)
        g = self.game('{"origin": "https://x.tmcdev.net"}')
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "advisory", "--deny", "tmcdev")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("pack-static gate failed", out)

    def test_strict_fails_on_unmet_compat(self):
        self.stub_compat(1)
        g = self.game()
        rc, out = self.run_script("pack-gates.sh", g, "--no-import", "--compat", "strict")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("::error::server-compat", out)

    def test_pre_tag_reads_release_yml(self):
        self.stub_compat(0); self.stub_boot(0)
        g = self.game('{"origin": "https://example.org"}')
        os.makedirs(os.path.join(self.tmp, "bin"))
        godot = os.path.join(self.tmp, "bin", "godot")
        open(godot, "w").write("#!/bin/sh\nexit 0\n")
        os.chmod(godot, 0o755)
        env = {**os.environ, "GODOT": godot}
        r = subprocess.run([os.path.join(self.scripts, "pre-tag.sh"), g], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        open(os.path.join(g, "content.lock.json"), "w").write('{"o": "x-tmc-dev tmcdev"}')
        subprocess.run(["git", "-C", g, "commit", "-qam", "bad"], check=True,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        r = subprocess.run([os.path.join(self.scripts, "pre-tag.sh"), g], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_validate_calls_it_advisory_after_the_import(self):
        t = open(os.path.join(ROOT, ".github", "workflows", "validate.yml")).read()
        self.assertIn("pack-gates.sh project", t)
        self.assertIn("--compat advisory", t)
        self.assertLess(t.index("check.sh project"), t.index("pack-gates.sh project"))


if __name__ == "__main__":
    unittest.main()
