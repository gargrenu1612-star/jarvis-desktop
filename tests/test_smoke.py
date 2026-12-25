"""Smoke tests: spin the real daemon on an ephemeral port, exercise auth, tiers,
approvals, denylist, fs scoping, workflows, audit. No apps are launched/slept —
low-risk tools are only asked for (approval path) or paused-blocked.

Run:  python -m unittest discover -s tests -v    (from jarvis-desktop/, PYTHONPATH=services/daemon)
"""
import json, os, sys, threading, unittest, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "daemon"))
os.environ["JARVIS_PROVIDER"] = "router"  # deterministic offline brain

from jarvis_daemon import server as S  # noqa: E402


class JarvisTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = S.make_server(host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.tok = S.SETTINGS.token

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def call(self, method, path, body=None, token="KEEP"):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Jarvis-Token", self.tok if token == "KEEP" else token)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def test_health_and_auth(self):
        code, r = self.call("GET", "/api/health", token="")
        self.assertEqual(code, 200); self.assertTrue(r["ok"])
        code, _ = self.call("GET", "/api/tools", token="wrong")
        self.assertEqual(code, 401)
        code, r = self.call("GET", "/api/tools")
        self.assertEqual(code, 200)
        tiers = {t["name"]: t["tier"] for t in r["tools"]}
        self.assertEqual(tiers["screenshot"], "read")
        self.assertEqual(tiers["run_shell"], "high")

    def test_chat_diagnostics_readonly(self):
        code, r = self.call("POST", "/api/chat", {"message": "diagnostics", "mode": "chat"})
        self.assertEqual(code, 200)
        self.assertEqual(r["provider"], "local-intent-router")
        self.assertEqual(r["steps"][0]["status"], "ok")
        self.assertIn("platform", r["steps"][0]["result"]["data"])

    def test_low_risk_needs_approval_in_chat_mode(self):
        code, r = self.call("POST", "/api/tools/invoke",
                            {"tool": "open_app", "args": {"name": "notepad"}, "mode": "chat"})
        self.assertEqual(r["step"]["status"], "approval_required")  # not launched

    def test_shell_approval_then_denylist(self):
        code, r = self.call("POST", "/api/chat", {"message": "diagnostics", "mode": "chat"})  # warm path
        code, r = self.call("POST", "/api/tools/invoke",
                            {"tool": "run_shell", "args": {"command": "Write-Output jarvis-ok"}, "mode": "auto-safe"})
        self.assertEqual(r["step"]["status"], "approval_required")
        aid = r["step"]["approval_id"]
        code, r = self.call("POST", f"/api/approvals/{aid}/approve", {})
        self.assertEqual(code, 200)
        self.assertEqual(r["steps"][0]["status"], "ok")
        self.assertIn("jarvis-ok", r["steps"][0]["result"]["data"]["stdout"])
        # denylist blocks even when requested with approved=true
        code, r = self.call("POST", "/api/tools/invoke",
                            {"tool": "run_shell", "args": {"command": "format C:"}, "mode": "auto-safe", "approved": True})
        self.assertEqual(r["step"]["status"], "error")
        self.assertIn("denylist", r["step"]["error"])

    def test_plan_mode_executes_nothing(self):
        code, r = self.call("POST", "/api/chat", {"message": "open notepad", "mode": "plan"})
        self.assertEqual(code, 200)
        self.assertTrue(r.get("plan_id"))
        self.assertEqual(r["steps"][0]["status"], "planned")

    def test_pause_blocks_and_fs_scope(self):
        self.call("POST", "/api/pause", {"paused": True})
        code, r = self.call("POST", "/api/tools/invoke",
                            {"tool": "set_volume", "args": {"mute": True}, "mode": "auto-safe", "approved": True})
        self.assertEqual(r["step"]["status"], "blocked")
        self.call("POST", "/api/pause", {"paused": False})
        code, r = self.call("POST", "/api/tools/invoke",
                            {"tool": "read_file", "args": {"path": r"C:\Windows\win.ini"}, "mode": "chat"})
        self.assertEqual(r["step"]["status"], "error")  # denylisted path

    def test_workflows_and_audit(self):
        code, r = self.call("POST", "/api/workflows/system_diagnostics/run", {"dry_run": False})
        self.assertEqual(code, 200); self.assertTrue(r["steps"])
        code, r = self.call("POST", "/api/workflows/workspace_cleanup/run", {"dry_run": True})
        self.assertEqual(code, 200)
        self.assertTrue(r["workflow"]["dry_run"])
        self.assertIn("preview_moves", r["workflow"])
        code, r = self.call("GET", "/api/audit?limit=20")
        self.assertGreater(len(r["entries"]), 0)
        self.assertIn("kind", r["entries"][-1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
