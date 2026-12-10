#!/usr/bin/env python3
"""Fails a repository that runs one of its own tracked scripts as a command while git tracks it 100644.

    scripts/check-exec-bits.py [project-dir]

A tracked shell script or workflow that calls `"$HERE/tools/x.sh" args` (command position, no
`bash`/`sh`/`python3` in front) needs x.sh executable in git. Without the bit the call dies with
"Permission denied" on every fresh clone, typically after the step that mattered already ran: a
publish wrapper sent the pack and then failed to run its follow-up step. A plain "every shebang file
must be +x" rule would flood (many helpers are run through an interpreter); this checks only the
scripts the repository itself runs directly.

Scanned: tracked `*.sh` files, `game.sh`-style extensionless shell scripts with a bash/sh shebang, and
the `run:` blocks of `.github/workflows/*.yml`. A path is resolved against the calling script's
directory, its parent (the `HERE=.../..` idiom), and the repository root. Exit 1 lists each call with
the `git update-index --chmod=+x` fix.
"""
import os
import re
import subprocess
import sys

# A command-position path: after start, ; & | ( ` or a keyword, optional quotes, a `$VAR/`,
# `${VAR}/`, `$(...)/` or `./` prefix, then a relative path ending in a script name.
CALL = re.compile(
    r"""(?:^|[;&|(`]|\b(?:then|do|else|exec|time|if|while|until|!))\s*"""
    r"""["']?(?P<pre>\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/|\$\([^()]*\)/|\./)?"""
    r"""(?P<path>(?:\.\./|[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:sh|py|bash))["']?(?=\s|$|;|\)|&|\|)""")
SHELL_SHEBANG = re.compile(rb"^#!\s*(?:/usr/bin/env\s+)?(?:/bin/|/usr/bin/)?(?:ba)?sh\b")


def norm(p):
    out = []
    for part in p.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not out:
                return None
            out.pop()
        else:
            out.append(part)
    return "/".join(out)


def calls_in(text):
    """(line number, path as written, had a prefix) for each command-position script call."""
    for n, line in enumerate(text.splitlines(), 1):
        s = line.split(" #", 1)[0]
        if s.lstrip().startswith("#"):
            continue
        for m in CALL.finditer(s):
            # "(tools/x.py)" in a message names a file; it runs nothing.
            if m.group(0).lstrip().startswith("(") and s[m.end():m.end() + 1] == ")" \
                    and not s[:m.start() + 1].rstrip().endswith("$("):
                continue
            yield n, m.group("path"), bool(m.group("pre"))


def run_blocks(text):
    """The `run:` script text of a workflow, with the line each block starts on."""
    try:
        import yaml
    except ImportError:
        return [(1, text)]
    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return []
    out = []
    for job in (doc.get("jobs") or {}).values():
        for st in (job or {}).get("steps") or []:
            if isinstance(st, dict) and isinstance(st.get("run"), str):
                out.append((1, st["run"]))
    return out


def problems(files, modes, read):
    """files: tracked paths; modes: path -> git mode; read(path) -> bytes. Returns messages."""
    out = []
    seen = set()
    for f in sorted(files):
        if f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")):
            base_dirs = [""]
            blocks = run_blocks(read(f).decode("utf-8", "replace"))
        elif f.endswith(".sh") or ("." not in os.path.basename(f) and SHELL_SHEBANG.match(read(f)[:64])):
            d = os.path.dirname(f)
            base_dirs = [d, os.path.dirname(d), ""] if d else [""]
            blocks = [(1, read(f).decode("utf-8", "replace"))]
        else:
            continue
        for _, text in blocks:
            for n, path, _pre in calls_in(text):
                target = None
                for b in base_dirs:
                    c = norm(f"{b}/{path}" if b else path)
                    if c in files:
                        target = c
                        break
                if target is None or modes.get(target) == "100755" or (f, target) in seen:
                    continue
                seen.add((f, target))
                out.append(f"{f}:{n}: runs {target} as a command, but git tracks it {modes.get(target)}: "
                           f"git update-index --chmod=+x {target}")
    return out


def main(argv):
    d = argv[1] if len(argv) > 1 else "."
    r = subprocess.run(["git", "-C", d, "ls-files", "-s", "-z"], capture_output=True)
    if r.returncode:
        print(f"git ls-files failed in {d}", file=sys.stderr)
        return 2
    modes = {}
    for rec in r.stdout.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        mode = meta.split()[0].decode()
        if mode in ("100644", "100755"):
            modes[path.decode()] = mode

    def read(p):
        try:
            with open(os.path.join(d, p), "rb") as fh:
                return fh.read()
        except OSError:
            return b""

    bad = problems(set(modes), modes, read)
    for b in bad:
        print(f"::error::{b}")
    if not bad:
        print("exec bits: every script this repository runs directly is executable in git")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
