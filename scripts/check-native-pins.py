#!/usr/bin/env python3
"""Fails a game that pins a native release older than its requires.floor.json asks for.

    scripts/check-native-pins.py <project-dir> [addons-root]

Each "# bootstrap-natives: <repo> <tag> [libdir]" line of .gitignore pins the /addons/<name> line
under it. Runs that link the release's whole addon tree (gs-bootstrap's natives_pin.sh) load the
scripts of <tag>, so <name>_api.gd's LEVEL at <tag> must reach the floor. The file is read from
<addons-root>/<repo> (default: beside gs-ci) when it has the tag, else from GitHub
(GS_RAW_BASE/<repo>/<tag>/...). A tag older than the api file is level 1. A tag that cannot be
read at all is a warning (offline), not a failure.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

PIN = re.compile(r"^# bootstrap-natives:\s+(\S+)\s+(\S+)")


def pins(gitignore):
    """(repo, tag, addon) per pin, as natives_pin.sh reads them: the first /addons/ line under it."""
    out, cur = [], None
    for line in gitignore.splitlines():
        m = PIN.match(line)
        if m:
            cur = m.groups()
        elif cur and line.startswith("# bootstrap-"):
            continue
        elif cur and line.startswith("/addons/"):
            out.append((*cur, line[len("/addons/"):].rstrip("/")))
            cur = None
        else:
            cur = None
    return out


def from_checkout(src, tag, path):
    """(tag is there, file text or None)."""
    git = ["git", "-c", "safe.directory=*", "-C", src]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if not os.path.exists(os.path.join(src, ".git")) or subprocess.run(
            git + ["rev-parse", "-q", "--verify", "refs/tags/" + tag], capture_output=True, env=env).returncode:
        return False, None
    r = subprocess.run(git + ["show", "refs/tags/%s:%s" % (tag, path)], capture_output=True, text=True, env=env)
    return True, r.stdout if r.returncode == 0 else None


def fetch(repo, tag, path):
    """File text, or None when the server says it is not there. Raises OSError when unreachable."""
    name = repo[3:] if repo.startswith("gs-") else repo
    base = os.environ.get("GS_RAW_BASE", "https://raw.githubusercontent.com/gamespice-platform")
    try:
        with urllib.request.urlopen(urllib.request.Request(
                "%s/%s/%s/%s" % (base, name, tag, path), headers={"User-Agent": "gs-ci"}), timeout=10) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    except urllib.error.URLError as e:
        if isinstance(e.reason, FileNotFoundError):
            return None
        raise


def level_at(root, repo, tag, addon):
    """The addon's LEVEL at the tag; None when the tag does not exist. Raises OSError when unreachable."""
    api = "addons/%s/%s_api.gd" % (addon, addon)
    have, text = from_checkout(os.path.join(root, repo), tag, api)
    if not have:
        text = fetch(repo, tag, api)
        have = text is not None or fetch(repo, tag, "addons/%s/plugin.cfg" % addon) is not None
    if not have:
        return None
    m = re.search(r"^const LEVEL\s*:?=\s*(\d+)", text or "", re.M)
    return int(m.group(1)) if m else 1


def problems(project, root):
    try:
        with open(os.path.join(project, "requires.floor.json"), encoding="utf-8") as f:
            floors = json.load(f).get("addons", {})
        with open(os.path.join(project, ".gitignore"), encoding="utf-8") as f:
            pinned = pins(f.read())
    except FileNotFoundError:
        return [], []
    bad, unread = [], []
    for repo, tag, addon in pinned:
        floor = floors.get(addon, 0)
        if floor <= 1:
            continue
        try:
            level = level_at(root, repo, tag, addon)
        except OSError as e:
            unread.append("%s %s: could not read (%s)" % (repo, tag, e))
            continue
        if level is None:
            bad.append(".gitignore pins %s %s, which is not a published tag" % (repo, tag))
        elif level < floor:
            bad.append(".gitignore pins %s %s (%s API %d), requires.floor.json needs %d: pin a release with level %d or newer"
                       % (repo, tag, addon, level, floor, floor))
    return bad, unread


def main(argv):
    if len(argv) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    root = argv[2] if len(argv) == 3 else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    bad, unread = problems(argv[1], root)
    for line in unread:
        print("WARN " + line)
    for line in bad:
        print("FAIL " + line)
    print("native pins: %d below the floor, %d unread" % (len(bad), len(unread)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
