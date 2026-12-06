#!/usr/bin/env python3
"""Fails a repository whose content.lock.json pins a pack version the CDN no longer serves.

    scripts/check-lock-served.py [project-dir] [--lock FILE]... [--ref REV] [--timeout S]

Every tracked content.lock.json (git ls-files, else a walk; or --lock FILE, or the files of --ref) is read and each
pinned pack's manifest is asked for at the same place tools/fetch_lock.sh in gs-bootstrap asks:
GS_CDN_URL (site root, "/content" is added), else the lock's origin, then its mirrors. HEAD first, then a GET for the
sha256 of the raw bytes. A manifest that is gone is how fc-weapons 1.3.0 vanished on 2026-12-06 and FC drew low-poly
stand-in weapons: nothing in git said so until a client failed to fetch.

  FAIL  the version answers 404/410 on every base, or its manifest sha256 differs from manifest_sha256
        (manifest_sha256_by_origin[base] wins when it names the base; GS_ORIGIN_ALIASES as in fetch_lock.sh).
  WARN  the pin is behind the pack's latest.json, or the pack is optional and not served.
  SKIP  the CDN cannot be reached (no network, DNS, timeout, 5xx): said clearly, exit 0, never a false red.
        GS_LOCK_SERVED=off skips the whole check. GS_CDN_CA=<file> trusts one extra CA. A pin on a non-prod CDN
        is judged against the dev site's own hashes only where manifest_sha256_by_origin has them.
Exit 0 clean (or skipped), 1 a pin fails, 2 bad usage.
"""
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request

ALIASES = [a.split("=", 1) for a in os.environ.get(
    "GS_ORIGIN_ALIASES", "https://dotgames.org=https://content.gamespice.net").split() if "=" in a]


def canon(u):
    u = u.rstrip("/")
    for old, new in ALIASES:
        old = old.rstrip("/")
        if u == old or u.startswith(old + "/"):
            return new.rstrip("/") + u[len(old):]
    return u


def bases_for(doc):
    cdn = os.environ.get("GS_CDN_URL", "").strip().rstrip("/")
    if cdn:
        return [cdn if cdn.endswith("/content") or "://" not in cdn else cdn + "/content"]
    out = [doc["origin"]] if doc.get("origin") else ["https://content.gamespice.net/content"]
    return [b.rstrip("/") for b in out + list(doc.get("mirrors", []))]


def tls():
    ca = os.environ.get("GS_CDN_CA", "")
    if not ca:
        return None
    c = ssl.create_default_context()
    c.load_verify_locations(cafile=ca)
    return c


class Net(Exception):
    pass


def request(url, method, timeout, ctx):
    # (status, bytes). A status >= 500 or any transport error is "cannot tell" (Net), never a verdict.
    req = urllib.request.Request(url, method=method, headers={"User-Agent": "gs-ci-check-lock-served/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status, r.read() if method == "GET" else b""
    except urllib.error.HTTPError as e:
        if e.code >= 500 or e.code in (408, 429):
            raise Net("HTTP %d" % e.code)
        return e.code, b""
    except (urllib.error.URLError, OSError) as e:
        raise Net(str(getattr(e, "reason", e)))


def vkey(v):
    return tuple(int(x) for x in re.findall(r"\d+", v.split("-")[0])[:4])


def expected(p, base):
    by = {canon(k): v for k, v in (p.get("manifest_sha256_by_origin") or {}).items()}
    return by.get(canon(base), p.get("manifest_sha256", ""))


def check_lock(name, doc, timeout, ctx, out):
    # Returns (fails, unreachable_count)
    fails = unreach = 0
    bases = bases_for(doc)
    for p in doc.get("packs", []):
        pid, ver, opt = p["id"], p["version"], bool(p.get("optional"))
        tag = "%s: %s %s" % (name, pid, ver)
        verdict, why, net = None, "", ""
        for b in bases:
            url = "%s/%s/%s/manifest.json" % (b, pid, ver)
            try:
                st, _ = request(url, "HEAD", timeout, ctx)
                if st == 405:
                    st = request(url, "GET", timeout, ctx)[0]
                if st in (404, 410):
                    verdict, why = "gone", "%s answers %d" % (url, st)
                    continue
                if st != 200:
                    verdict, why = "gone", "%s answers %d" % (url, st)
                    continue
                st, body = request(url, "GET", timeout, ctx)
                if st != 200:
                    verdict, why = "gone", "%s answers %d" % (url, st)
                    continue
                want, got = expected(p, b), hashlib.sha256(body).hexdigest()
                if want and got != want:
                    verdict, why = "hash", "manifest sha256 %s... is not the pinned %s... at %s" % (got[:12], want[:12], b)
                    continue
                verdict = "ok"
                break
            except Net as e:
                net = str(e)
        if verdict is None:
            unreach += 1
            out.append("SKIP %s: CDN not reachable (%s)" % (tag, net))
            continue
        if verdict == "ok":
            try:
                st, body = request("%s/%s/latest.json" % (b, pid), "GET", timeout, ctx)
                latest = json.loads(body).get("version", "") if st == 200 else ""
                if latest and "-dev." not in latest and vkey(latest) > vkey(ver):
                    out.append("WARN %s: behind latest %s (bump the pin when ready)" % (tag, latest))
            except (Net, ValueError):
                pass
            continue
        if opt:
            out.append("WARN %s: optional pack not usable: %s" % (tag, why))
            continue
        fails += 1
        what = "NOT SERVED" if verdict == "gone" else "HASH MISMATCH"
        out.append("FAIL %s: %s, %s. Repin to a served version (the pack's latest.json names one), or republish." % (tag, what, why))
    return fails, unreach


def find_locks(root, ref):
    if ref:
        names = subprocess.run(["git", "-C", root, "ls-tree", "-r", "--name-only", ref], capture_output=True, text=True).stdout.split("\n")
        return [(n, json.loads(subprocess.run(["git", "-C", root, "show", "%s:%s" % (ref, n)], capture_output=True, text=True).stdout))
                for n in names if os.path.basename(n) == "content.lock.json"]
    r = subprocess.run(["git", "-C", root, "ls-files"], capture_output=True, text=True)
    names = r.stdout.split("\n") if r.returncode == 0 else [
        os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs]
    out = []
    for n in names:
        if os.path.basename(n) == "content.lock.json" and os.path.isfile(os.path.join(root, n)):
            out.append((n, json.load(open(os.path.join(root, n)))))
    return out


def main(argv):
    root, locks, ref, timeout = ".", [], "", 15.0
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--lock" and i + 1 < len(argv):
            locks.append(argv[i + 1]); i += 1
        elif a == "--ref" and i + 1 < len(argv):
            ref = argv[i + 1]; i += 1
        elif a == "--timeout" and i + 1 < len(argv):
            timeout = float(argv[i + 1]); i += 1
        elif a.startswith("-"):
            print("usage: check-lock-served.py [project-dir] [--lock FILE]... [--ref REV] [--timeout S]", file=sys.stderr)
            return 2
        else:
            root = a
        i += 1
    if os.environ.get("GS_LOCK_SERVED", "") == "off":
        print("check-lock-served: skipped (GS_LOCK_SERVED=off)")
        return 0
    try:
        found = [(l, json.load(open(l))) for l in locks] if locks else find_locks(root, ref)
    except (OSError, ValueError) as e:
        print("check-lock-served: cannot read a lock: %s" % e, file=sys.stderr)
        return 2
    if not found:
        print("check-lock-served: no content.lock.json, nothing pinned")
        return 0
    ctx, out, fails, unreach, pins = tls(), [], 0, 0, 0
    for name, doc in found:
        pins += len(doc.get("packs", []))
        f, u = check_lock(name, doc, timeout, ctx, out)
        fails += f
        unreach += u
    print("\n".join(out))
    if unreach == pins and pins:
        print("check-lock-served: CDN unreachable, %d pin(s) not checked (offline is not a failure)" % pins)
    print("check-lock-served: %d lock(s), %d pin(s), %d fail" % (len(found), pins, fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
