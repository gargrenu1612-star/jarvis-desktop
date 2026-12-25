"""Local daemon: binds 127.0.0.1 only, token-auth on every /api/* except /api/health.
Serves the HUD UI same-origin. Run: python -m jarvis_daemon.server  (see start.ps1)
"""
from __future__ import annotations
import hmac, json, mimetypes, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from . import agent, tools as T
from .agent import Context
from .audit import AuditLog
from .config import load_settings, PROJECT_ROOT
from .workflows import WORKFLOWS

UI_DIR = PROJECT_ROOT / "apps" / "ui"
SETTINGS = load_settings()
CTX = Context(SETTINGS, AuditLog(SETTINGS.data_dir / "audit.jsonl"))


def _provider_label():
    if SETTINGS.provider == "router":
        return "local-intent-router"
    if SETTINGS.openai_api_key:
        return f"openai-compatible:{SETTINGS.openai_model}"
    return f"ollama:{SETTINGS.ollama_model} (fallback: intent router)"


class Handler(BaseHTTPRequestHandler):
    server_version = "JARVIS/0.1"

    def log_message(self, *a):  # keep console clean; audit log is the record
        pass

    # ---------- helpers
    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=str).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self, query=None):
        tok = self.headers.get("X-Jarvis-Token", "")
        if not tok and query and "token" in query:
            tok = query["token"][0]
        return hmac.compare_digest(tok or "", SETTINGS.token)

    def _body(self):
        n = min(int(self.headers.get("Content-Length", 0) or 0), 1_000_000)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8", "replace"))
        except Exception:
            return {}

    # ---------- routes
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        path = u.path
        if path == "/api/health":
            return self._send(200, {"ok": True, "paused": CTX.paused,
                                    "provider": SETTINGS.provider, "token_required": True,
                                    "port": SETTINGS.port})
        if path == "/config.js":
            # Served over loopback only (daemon binds 127.0.0.1); same trust as data/token.txt.
            return self._send(200, f"window.JARVIS_CONFIG={{token:{json.dumps(SETTINGS.token)},"
                                   f"port:{SETTINGS.port},provider:{json.dumps(_provider_label())}}};",
                              "application/javascript")
        if path in ("/", "/index.html", "/app.css", "/app.js"):
            f = UI_DIR / ("index.html" if path in ("/", "/index.html") else path[1:])
            if not f.exists():
                return self._send(404, {"error": "UI not built/found"})
            return self._send(200, f.read_bytes(), mimetypes.guess_type(str(f))[0] or "text/html")
        if path.startswith("/api/screenshot/"):
            if not self._authed(q):
                return self._send(401, {"error": "bad token"})
            f = (SETTINGS.data_dir / "screenshots" / Path(path).name).resolve()
            if f.parent != (SETTINGS.data_dir / "screenshots").resolve() or not f.exists():
                return self._send(404, {"error": "no such screenshot"})
            return self._send(200, f.read_bytes(), "image/png")
        if not path.startswith("/api/"):
            return self._send(404, {"error": "not found"})
        if not self._authed(q):
            return self._send(401, {"error": "bad or missing X-Jarvis-Token"})
        if path == "/api/tools":
            return self._send(200, {"tools": T.public_schemas()})
        if path == "/api/policy":
            return self._send(200, SETTINGS.policy)
        if path == "/api/workflows":
            return self._send(200, {"workflows": WORKFLOWS})
        if path == "/api/audit":
            return self._send(200, {"entries": CTX.audit.tail(int(q.get("limit", ["100"])[0]))})
        if path == "/api/windows":
            return self._send(200, agent.execute_one(CTX, "list_windows", {}, "chat", approved=True))
        if path == "/api/system":
            return self._send(200, agent.execute_one(CTX, "get_system_info", {"include_processes": True}, "chat", approved=True))
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        if not self._authed():
            return self._send(401, {"error": "bad or missing X-Jarvis-Token"})
        body = self._body()
        try:
            if path == "/api/chat":
                return self._send(200, agent.handle_chat(CTX, str(body.get("message", "")),
                                                         str(body.get("mode", "chat"))))
            if path == "/api/tools/invoke":
                step = agent.execute_one(CTX, str(body.get("tool", "")), body.get("args") or {},
                                         str(body.get("mode", "chat")),
                                         approved=bool(body.get("approved")))
                return self._send(200, {"step": step})
            if path.startswith("/api/approvals/") and path.endswith("/approve"):
                aid = path.split("/")[3]
                return self._send(200, agent.approve(CTX, aid))
            if path.startswith("/api/approvals/") and path.endswith("/deny"):
                aid = path.split("/")[3]
                return self._send(200, agent.deny(CTX, aid))
            if path.startswith("/api/plans/") and path.endswith("/execute"):
                return self._send(200, agent.run_plan(CTX, path.split("/")[3]))
            if path.startswith("/api/workflows/") and path.endswith("/run"):
                wid = path.split("/")[3]
                return self._send(200, agent.run_workflow(CTX, wid, bool(body.get("dry_run", True)),
                                                          str(body.get("mode", "auto-safe"))))
            if path == "/api/pause":
                CTX.paused = bool(body.get("paused", True))
                CTX.audit.append({"kind": "pause", "paused": CTX.paused})
                return self._send(200, {"paused": CTX.paused})
            if path == "/api/abort":
                CTX.abort.set()
                CTX.audit.append({"kind": "abort"})
                return self._send(200, {"aborted": True})
        except KeyError as e:
            return self._send(404, {"error": f"unknown: {e}"})
        except Exception as e:
            return self._send(500, {"error": str(e)[:500]})
        return self._send(404, {"error": "not found"})


def make_server(host=None, port=None):
    return ThreadingHTTPServer((host or SETTINGS.host, port if port is not None else SETTINGS.port), Handler)


def main():
    srv = make_server()
    print(f"JARVIS daemon on http://{SETTINGS.host}:{srv.server_address[1]}  "
          f"provider={_provider_label()}  paused={CTX.paused}", flush=True)
    print(f"Token file: {SETTINGS.token_path}  Audit: {SETTINGS.data_dir / 'audit.jsonl'}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
