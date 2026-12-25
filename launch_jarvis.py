"""Windowless double-click launcher (run it with pythonw.exe — no console window).

Opens the HUD in the default browser and serves until the process is stopped
(Task Manager: pythonw.exe). If JARVIS is already running, it just opens the HUD.
Errors go to data/launcher.log so failures are diagnosable without a console.
"""
import sys, threading, traceback, urllib.request, webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "services" / "daemon"))


def _already_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def main():
    from jarvis_daemon import server as S
    url = f"http://127.0.0.1:{S.SETTINGS.port}"
    if _already_up(S.SETTINGS.port):
        webbrowser.open(url)
        return
    threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    S.make_server().serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log = ROOT / "data" / "launcher.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
