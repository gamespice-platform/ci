"""package-native.sh builds the Windows and Linux zips of a game; fetch-export-templates.sh installs
the templates. Run: python3 -m unittest discover -s tests

No network and no Godot: `godot` is a stub shell script that fakes --import and --export-release
(it writes the exe and the pck the preset names), natives come from a file:// release directory,
and the "Linux build" is a shell script that prints what the test tells it to.
"""
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")

STUB_GODOT = r'''#!/usr/bin/env bash
# fake godot: --import does nothing; --export-release <preset> <path> writes the exe and the pck
while [ $# -gt 0 ]; do
    case $1 in
        --export-release) preset=$2; path=$3; shift 3 ;;
        *) shift ;;
    esac
done
[ -n "${path:-}" ] || exit 0
[ -z "${STUB_NO_EXPORT:-}" ] || exit 0
mkdir -p "$(dirname "$path")"
printf '#!/usr/bin/env bash\n%s\nexit %s\n' "${STUB_BOOT_OUTPUT:+echo \"$STUB_BOOT_OUTPUT\"}" "${STUB_BOOT_EXIT:-0}" > "$path"
python3 - "${path%.*}.pck" <<'PY'
import os, struct, sys
names = [n for n in os.environ.get("STUB_PCK_FILES", "res://project.godot").split(",") if n]
body = b"x" * int(os.environ.get("STUB_PCK_BYTES", "10"))
head = b"GDPC" + struct.pack("<I", 2) + b"\0" * 24 + struct.pack("<Q", 64 + len(body))
with open(sys.argv[1], "wb") as f:
    f.write(head.ljust(64, b"\0") + body + struct.pack("<I", len(names)))
    for n in names:
        raw = n.encode() + b"\0"
        raw += b"\0" * (-len(raw) % 4)
        f.write(struct.pack("<I", len(raw)) + raw + struct.pack("<QQ", 64, len(body)) + b"\0" * 20)
PY
'''

PRESETS = '''[preset.0]
name="Win"
platform="Windows Desktop"
include_filter="*.yml, cfg/*"
export_path="build/win.exe"

[preset.1]
name="Lin"
platform="Linux"
include_filter="*.yml, cfg/*"
export_path="build/lin.x86_64"
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def sha(path, algo="sha256"):
    with open(path, "rb") as f:
        return hashlib.new(algo, f.read()).hexdigest()


class PackageNative(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsci-native-")
        self.project = os.path.join(self.tmp, "game")
        self.out = os.path.join(self.tmp, "out")
        self.cache = os.path.join(self.tmp, "cache")
        self.godot = os.path.join(self.tmp, "godot")
        write(self.godot, STUB_GODOT)
        os.chmod(self.godot, 0o755)
        tdir = os.path.join(self.cache, self.pinned_version(), "templates")
        for f in ("version.txt", "linux_release.x86_64", "windows_release_x86_64.exe",
                  "windows_release_x86_64_console.exe"):
            write(os.path.join(tdir, f), "t")
        write(os.path.join(self.project, "project.godot"), "config_version=5\n")
        write(os.path.join(self.project, "export_presets.example.cfg"), PRESETS)
        self.releases = os.path.join(self.tmp, "gh")
        self.env = dict(os.environ, XDG_DATA_HOME=os.path.join(self.tmp, "xdg"),
                        GS_NATIVES_BASE="file://" + self.releases, HOME=self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def pinned_version():
        with open(os.path.join(ROOT, "godot.pin")) as f:
            for line in f:
                if line.startswith("GODOT_VERSION="):
                    return line.strip().split("=", 1)[1]

    def natives(self, repo="gs-sim", tag="v1.0.0", addon="gs_sim", platforms=("linux-x86_64", "windows-x86_64"),
                skip=()):
        """A fake release: <base>/sim/releases/download/<tag>/ with a zip per platform."""
        rel = os.path.join(self.releases, repo[3:], "releases", "download", tag)
        os.makedirs(rel, exist_ok=True)
        lines = []
        for plat in platforms:
            if plat in skip:
                continue
            lib = "libgs_sim.so" if plat.startswith("linux") else "gs_sim.dll"
            z = os.path.join(rel, "%s-1.0.0-%s.zip" % (addon, plat))
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("addons/%s/bin/%s/%s" % (addon, plat, lib), "lib")
                zf.writestr("addons/%s/%s.gdextension" % (addon, addon),
                            '[libraries]\n%s.release.x86_64 = "res://addons/%s/bin/%s/%s"\n'
                            % (plat.split("-")[0], addon, plat, lib))
            lines.append("%s  %s" % (sha(z), os.path.basename(z)))
        write(os.path.join(rel, "SHA256SUMS.natives"), "\n".join(lines) + "\n")
        write(os.path.join(self.project, ".gitignore"),
              "# bootstrap-natives: %s %s\n/addons/%s\n" % (repo, tag, addon))
        os.makedirs(os.path.join(self.project, "addons", addon), exist_ok=True)

    def run_native(self, *extra, **env):
        e = dict(self.env, **env)
        return subprocess.run([os.path.join(SCRIPTS, "package-native.sh"), self.project, "1.2.3",
                               "--out", self.out, "--name", "mygame", "--godot", self.godot,
                               "--templates-cache", self.cache, *extra],
                              capture_output=True, text=True, env=e)

    def test_builds_both_zips_and_lists_them_in_sha256sums(self):
        self.natives()
        r = self.run_native()
        self.assertEqual(r.returncode, 0, r.stderr)
        for plat, exe in (("windows", "mygame.exe"), ("linux", "mygame.x86_64")):
            top = "mygame-1.2.3-%s-x86_64" % plat
            names = zipfile.ZipFile(os.path.join(self.out, top + ".zip")).namelist()
            self.assertIn("%s/%s" % (top, exe), names)
            self.assertIn("%s/mygame.pck" % top, names)
        win = zipfile.ZipFile(os.path.join(self.out, "mygame-1.2.3-windows-x86_64.zip")).namelist()
        self.assertIn("mygame-1.2.3-windows-x86_64/gs_sim.dll", win)
        lin = zipfile.ZipFile(os.path.join(self.out, "mygame-1.2.3-linux-x86_64.zip")).namelist()
        self.assertIn("mygame-1.2.3-linux-x86_64/libgs_sim.so", lin)
        self.assertNotIn("mygame-1.2.3-linux-x86_64/gs_sim.dll", lin)
        sums = open(os.path.join(self.out, "SHA256SUMS")).read()
        self.assertIn("mygame-1.2.3-windows-x86_64.zip", sums)
        self.assertIn("mygame-1.2.3-linux-x86_64.zip", sums)
        self.assertFalse(os.path.exists(os.path.join(self.project, "export_presets.cfg")),
                         "the installed presets file is removed again")

    def test_a_pck_holding_a_cdn_map_pack_fails_and_names_the_folder(self):
        self.natives()
        r = self.run_native(STUB_PCK_FILES="res://project.godot,res://maps/custom/pgc_a.bin,res://maps/pg_flatgrass.tscn")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("FORBIDDEN maps/custom/", r.stderr)
        self.assertNotIn("maps/pg_flatgrass", r.stderr)
        self.assertEqual([f for f in os.listdir(self.out) if f.endswith(".zip")], [])

    def test_a_folder_the_gitignore_links_from_a_maps_repository_is_forbidden_and_excluded(self):
        self.natives()
        with open(os.path.join(self.project, ".gitignore"), "a") as f:
            f.write("# bootstrap-link: mg-wipeout-maps/courses ci\n/courses\n"
                    "# bootstrap-link: some-addon/bits\n/bits\n")
        write(os.path.join(self.project, "export_presets.cfg"), PRESETS.replace(
            'export_path="build/lin', 'exclude_filter="tools/*"\nexport_path="build/lin'))
        r = self.run_native(STUB_PCK_FILES="res://project.godot,res://courses/c1.json,res://bits/b.json")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("FORBIDDEN courses/", r.stderr)
        self.assertNotIn("FORBIDDEN bits/", r.stderr)
        cfg = open(os.path.join(self.project, "export_presets.cfg")).read()
        self.assertNotIn("courses/*", cfg)   # the game's own file is put back untouched

    def test_the_default_preset_excludes_the_cdn_map_folders(self):
        cfg = open(os.path.join(ROOT, "ci", "native", "export_presets.cfg")).read()
        for p in ("maps/custom/*", "worlds/*", "worlds_dm/*", "maps/imported_dm/*"):
            self.assertIn(p, cfg)

    def test_a_zip_over_the_release_asset_cap_fails_and_names_the_biggest_paths(self):
        self.natives()
        r = self.run_native(GS_NATIVE_MAX_ASSET_BYTES="300")
        self.assertEqual(r.returncode, 1)
        self.assertIn("over 300", r.stderr)
        self.assertIn("project.godot", r.stderr)   # the biggest paths in the pck are named
        self.assertEqual([f for f in os.listdir(self.out) if f.endswith(".zip")], [])

    def test_a_zip_over_the_release_asset_cap_is_split_into_joinable_parts_when_allowed(self):
        self.natives()
        r = self.run_native("--allow-split", GS_NATIVE_MAX_ASSET_BYTES="300")
        self.assertEqual(r.returncode, 0, r.stderr)
        top = "mygame-1.2.3-linux-x86_64.zip"
        self.assertFalse(os.path.exists(os.path.join(self.out, top)))
        parts = sorted(f for f in os.listdir(self.out) if f.startswith(top + ".0"))
        self.assertGreater(len(parts), 1)
        joined = os.path.join(self.out, "joined.zip")
        with open(joined, "wb") as w:
            for f in parts:
                w.write(open(os.path.join(self.out, f), "rb").read())
        self.assertIn("mygame-1.2.3-linux-x86_64/mygame.pck", zipfile.ZipFile(joined).namelist())
        sums = open(os.path.join(self.out, "SHA256SUMS")).read()
        for f in parts:
            self.assertIn(f, sums)

    def test_a_games_own_export_presets_cfg_is_put_back(self):
        write(os.path.join(self.project, "export_presets.cfg"), PRESETS + "; mine\n")
        self.assertEqual(self.run_native().returncode, 0)
        self.assertIn("; mine", open(os.path.join(self.project, "export_presets.cfg")).read())

    def test_a_game_without_presets_gets_the_default(self):
        os.remove(os.path.join(self.project, "export_presets.example.cfg"))
        r = self.run_native()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('preset "Linux x86_64"', r.stderr)

    def test_a_platform_the_natives_lack_fails(self):
        self.natives(skip=("windows-x86_64",))
        r = self.run_native()
        self.assertEqual(r.returncode, 1)
        self.assertIn("has no windows-x86_64 library", r.stderr)

    def test_a_tampered_natives_zip_fails(self):
        self.natives()
        rel = os.path.join(self.releases, "sim", "releases", "download", "v1.0.0")
        with open(os.path.join(rel, "gs_sim-1.0.0-linux-x86_64.zip"), "ab") as f:
            f.write(b"x")
        r = self.run_native("--platforms", "linux")
        self.assertEqual(r.returncode, 1)
        self.assertIn("checksum mismatch", r.stderr)

    def test_an_export_that_writes_nothing_fails(self):
        r = self.run_native(STUB_NO_EXPORT="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no mygame.exe was written", r.stderr)

    def test_a_linux_build_with_a_script_error_fails_the_boot_gate(self):
        r = self.run_native("--platforms", "linux", STUB_BOOT_OUTPUT="SCRIPT ERROR: Parse Error: x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("did not boot cleanly", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, "mygame-1.2.3-linux-x86_64.zip")))

    def test_a_linux_build_that_exits_non_zero_fails_the_boot_gate(self):
        r = self.run_native("--platforms", "linux", STUB_BOOT_EXIT="3")
        self.assertEqual(r.returncode, 1)
        self.assertIn("exit 3", r.stderr)

    def test_a_preset_without_the_cfg_filter_fails_first(self):
        write(os.path.join(self.project, "export_presets.example.cfg"), PRESETS.replace("*.yml, cfg/*", "*.json"))
        r = self.run_native()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.out, "mygame-1.2.3-linux-x86_64.zip")))

    def test_a_runtime_native_cfg_is_bundled_beside_the_exe(self):
        base = os.path.join(self.project, "addons", "gs_net", "native")
        write(os.path.join(base, "gs_net_native.cfg"),
              'entry_symbol = "x"\nlinux.release.x86_64 = "bin/libn.so"\nwindows.release.x86_64 = "bin/n.dll"\n')
        write(os.path.join(base, "bin", "libn.so"), "l")
        write(os.path.join(base, "bin", "n.dll"), "w")
        r = self.run_native()
        self.assertEqual(r.returncode, 0, r.stderr)
        names = zipfile.ZipFile(os.path.join(self.out, "mygame-1.2.3-windows-x86_64.zip")).namelist()
        self.assertIn("mygame-1.2.3-windows-x86_64/gs_net_native/bin/n.dll", names)
        self.assertIn("mygame-1.2.3-windows-x86_64/gs_net_native/gs_net_native.cfg", names)

    def test_a_runtime_native_without_its_library_fails(self):
        base = os.path.join(self.project, "addons", "gs_net", "native")
        write(os.path.join(base, "gs_net_native.cfg"),
              'entry_symbol = "x"\nlinux.release.x86_64 = "bin/libn.so"\nwindows.release.x86_64 = "bin/n.dll"\n')
        r = self.run_native()
        self.assertEqual(r.returncode, 1)
        self.assertIn("GDScript fallback", r.stderr)

    def test_an_unpinned_runtime_native_names_the_pin_line_to_add(self):
        self.natives()
        base = os.path.join(self.project, "addons", "gs_net", "native")
        write(os.path.join(base, "gs_net_native.cfg"),
              'entry_symbol = "x"\nlinux.release.x86_64 = "bin/libn.so"\nwindows.release.x86_64 = "bin/n.dll"\n')
        r = self.run_native()
        self.assertEqual(r.returncode, 1)
        self.assertIn("# bootstrap-natives: gs-net <release tag> native/bin", r.stderr)

    def test_a_pinned_runtime_native_gets_no_pin_hint(self):
        self.natives(repo="gs-net", addon="gs_net")
        base = os.path.join(self.project, "addons", "gs_net", "native")
        write(os.path.join(base, "gs_net_native.cfg"),
              'entry_symbol = "x"\nlinux.release.x86_64 = "bin/libn.so"\nwindows.release.x86_64 = "bin/n.dll"\n')
        r = self.run_native()
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("has no pin", r.stderr)


class FetchExportTemplates(unittest.TestCase):
    def test_a_wrong_checksum_is_fatal_and_deletes_the_download(self):
        tmp = tempfile.mkdtemp(prefix="gsci-tpl-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        bad = os.path.join(tmp, "bad.tpz")
        write(bad, "not templates")
        env = dict(os.environ, GS_TEMPLATES_URL="file://" + bad, XDG_DATA_HOME=os.path.join(tmp, "x"))
        r = subprocess.run([os.path.join(SCRIPTS, "fetch-export-templates.sh"), "--cache", os.path.join(tmp, "c")],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("SHA512 MISMATCH", r.stderr)
        self.assertEqual([f for _, _, fs in os.walk(os.path.join(tmp, "c")) for f in fs if f.endswith(".tpz")], [])


class ReleaseWiring(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, ".github", "workflows", "release.yml")) as f:
            self.yml = f.read()

    def test_native_is_an_opt_in_boolean(self):
        i = self.yml.index("\n            native:")
        block = self.yml[i:i + 1000]
        self.assertIn("type: boolean", block)
        self.assertIn("default: false", block)

    def test_the_native_step_runs_the_script_only_when_asked(self):
        self.assertIn("scripts/package-native.sh", self.yml)
        i = self.yml.index("package-native.sh")
        self.assertIn("if: inputs.native", self.yml[self.yml.rfind("- name:", 0, i):i])

    def test_the_runtime_is_fetched_for_native(self):
        self.assertNotIn("if: inputs.pack || inputs.bundle\n", self.yml)


if __name__ == "__main__":
    unittest.main()
