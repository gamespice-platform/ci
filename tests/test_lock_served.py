"""Fixtures for check-lock-served.py against a local CDN stub. Run: python3 -m unittest discover -s tests"""
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "check-lock-served.py")
GOOD = b'{"payload":"good"}'
SHA = hashlib.sha256(GOOD).hexdigest()


class Cdn(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self.path == "/content/o/p/1.0.0/manifest.json" or self.path == "/content/o/p/1.1.0/manifest.json":
            return self._send(200, GOOD)
        if self.path == "/content/o/p/latest.json":
            return self._send(200, b'{"version":"1.1.0"}')
        if self.path == "/content/o/boom/1.0.0/manifest.json":
            return self._send(503)
        self._send(404)


class LockServed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cdn)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def run_check(self, packs, url=None, env=None):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "content.lock.json"), "w") as f:
            json.dump({"format": 1, "origin": "https://example.invalid/content", "packs": packs}, f)
        e = dict(os.environ, GS_CDN_URL=url or self.url, **(env or {}))
        r = subprocess.run([sys.executable, "-I", SCRIPT, d, "--timeout", "3"], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout

    def pack(self, ver, sha=SHA, **kw):
        return dict({"id": "o/p", "version": ver, "manifest_sha256": sha, "kind": "pack"}, **kw)

    def test_served_current_is_clean(self):
        rc, out = self.run_check([self.pack("1.1.0")])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("WARN", out)

    def test_missing_version_fails(self):
        rc, out = self.run_check([self.pack("1.3.0")])
        self.assertEqual(rc, 1)
        self.assertIn("NOT SERVED", out)

    def test_hash_mismatch_fails_and_by_origin_wins(self):
        rc, out = self.run_check([self.pack("1.1.0", sha="0" * 64)])
        self.assertEqual((rc, "HASH MISMATCH" in out), (1, True))
        rc, out = self.run_check([self.pack("1.1.0", sha="0" * 64, manifest_sha256_by_origin={self.url + "/content": SHA})])
        self.assertEqual(rc, 0, out)

    def test_behind_latest_warns_only(self):
        rc, out = self.run_check([self.pack("1.0.0")])
        self.assertEqual(rc, 0)
        self.assertIn("WARN", out)
        self.assertIn("behind latest 1.1.0", out)

    def test_optional_missing_warns_only(self):
        rc, out = self.run_check([self.pack("9.9.9", optional=True)])
        self.assertEqual(rc, 0)
        self.assertIn("WARN", out)

    def test_unreachable_cdn_skips(self):
        rc, out = self.run_check([self.pack("1.3.0")], url="http://127.0.0.1:1")
        self.assertEqual(rc, 0, out)
        self.assertIn("offline is not a failure", out)

    def test_server_error_is_not_a_verdict(self):
        rc, out = self.run_check([dict(self.pack("1.0.0"), id="o/boom")])
        self.assertEqual(rc, 0, out)
        self.assertIn("SKIP", out)

    def test_no_lock_and_off_switch(self):
        d = tempfile.mkdtemp()
        r = subprocess.run([sys.executable, "-I", SCRIPT, d], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        rc, out = self.run_check([self.pack("1.3.0")], env={"GS_LOCK_SERVED": "off"})
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
