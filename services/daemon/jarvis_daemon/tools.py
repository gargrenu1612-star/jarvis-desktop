"""Tool registry. All OS interaction lives here (daemon side), never in browser JS.

Tools are plain functions returning {ok, summary, data?, undo?}.
Windows automation goes through PowerShell (the supported shell on Windows 11);
filesystem/shell-root tools are cross-platform.
"""
from __future__ import annotations
import fnmatch, json, os, platform, re, shutil, subprocess, sys, time, zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from .policy import PolicyError, classify, resolve_allowed, check_command, TIERS

IS_WIN = sys.platform == "win32"


class ToolError(RuntimeError):
    pass


def _ps(script: str, timeout: int = 20) -> str:
    """Run a PowerShell snippet, return stdout. Raises ToolError on failure."""
    if not IS_WIN:
        raise ToolError("this tool needs Windows/PowerShell")
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        raise ToolError("PowerShell not found on PATH")
    p = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise ToolError((p.stderr or p.stdout or "powershell failed").strip()[:500])
    return p.stdout.strip()


def _json_ps(script: str, timeout: int = 20):
    out = _ps(script + " | ConvertTo-Json -Depth 4 -Compress", timeout)
    if not out:
        return []
    data = json.loads(out)
    return [data] if isinstance(data, dict) else data


def _ok(summary, data=None, undo=None):
    r = {"ok": True, "summary": summary}
    if data is not None:
        r["data"] = data
    if undo:
        r["undo"] = undo
    return r


# ---------------------------------------------------------------- apps/windows
APP_ALIASES = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe",
    "explorer": "explorer.exe", "terminal": "wt.exe", "windows terminal": "wt.exe",
    "powershell": "powershell.exe", "settings": "ms-settings:", "camera": "microsoft.windows.camera:",
    "paint": "mspaint.exe", "snipping tool": "SnippingTool.exe",
    "chrome": "chrome.exe", "code": "code.exe", "vs code": "code.exe", "spotify": "Spotify.exe",
    "discord": "Discord.exe", "steam": "steam.exe", "vlc": "vlc.exe",
}


def open_app(ctx, args):
    name = str(args.get("name") or args.get("target") or "").strip()
    if not name:
        raise ToolError("open_app needs 'name'")
    if IS_WIN and re.fullmatch(r"[A-Za-z][A-Za-z0-9 _.\-:]*", name):
        target = APP_ALIASES.get(name.lower(), name)
        if target.endswith(":") or target.startswith("ms-"):
            _ps(f"Start-Process '{target}'")
        else:
            exe = target if target.lower().endswith(".exe") else target + ".exe"
            _ps(f"Start-Process '{exe}' -ErrorAction SilentlyContinue; if (-not $?) {{ Start-Process '{name}' }}")
        return _ok(f"Launched {name}.", {"target": target})
    if os.path.isfile(name):  # opening an allowed file, e.g. notes.txt
        p = resolve_allowed(name, ctx.settings, must_exist=True)
        if IS_WIN:
            os.startfile(str(p))  # noqa: S606 - scoped by resolve_allowed above
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return _ok(f"Opened {p.name}.", {"path": str(p)})
    raise ToolError(f"refusing to launch {name!r}: use a plain app name or an allowed file path")


def focus_app(ctx, args):
    name = str(args.get("name") or "").strip()
    if not name:
        raise ToolError("focus_app needs 'name'")
    _ps(f"(New-Object -ComObject WScript.Shell).AppActivate('{name.replace(chr(39), chr(39)+chr(39))}')")
    return _ok(f"Focused {name}.")


def close_app(ctx, args):
    name = str(args.get("name") or "").strip().replace(".exe", "")
    if not name or not re.fullmatch(r"[A-Za-z0-9 _.\-]+", name):
        raise ToolError("close_app needs a plain process/app name")
    _ps(f"Get-Process '{name}' -ErrorAction SilentlyContinue | ForEach-Object {{ $_.CloseMainWindow() | Out-Null }}")
    return _ok(f"Asked {name} to close gracefully.", undo={"tool": "open_app", "args": {"name": name}})


def list_windows(ctx, args):
    rows = _json_ps("Get-Process | Where-Object { $_.MainWindowTitle } | "
                    "Select-Object @{n='process';e={$_.ProcessName}}, Id, MainWindowTitle")
    wins = [{"process": r.get("process"), "pid": r.get("Id"), "title": r.get("MainWindowTitle")} for r in rows]
    return _ok(f"{len(wins)} window(s) open.", wins)


def list_processes(ctx, args):
    n = int(args.get("limit", 15))
    rows = _json_ps(f"Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First {n} "
                    "ProcessName, Id, @{n='mem_mb';e={[math]::Round($_.WorkingSet64/1MB,1)}}, CPU")
    return _ok(f"Top {len(rows)} processes by memory.", rows)


def arrange_windows(ctx, args):
    script = r"""
Add-Type @"
using System; using System.Runtime.InteropServices;
public class W { [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x,int y,int cx,int cy,uint f); }
"@
$sw=[System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
Add-Type -AssemblyName System.Windows.Forms
$left=Get-Process notepad -ErrorAction SilentlyContinue | Select-Object -First 1
$right=Get-Process explorer -ErrorAction SilentlyContinue | Select-Object -First 1
if($left){ [W]::SetWindowPos($left.MainWindowHandle,[IntPtr]::Zero,$sw.Left,$sw.Top,$sw.Width/2,$sw.Height,0x0040) }
if($right){ [W]::SetWindowPos($right.MainWindowHandle,[IntPtr]::Zero,$sw.Left+$sw.Width/2,$sw.Top,$sw.Width/2,$sw.Height,0x0040) }
'attempted'
"""
    try:
        _ps(script, timeout=25)
        return _ok("Arranged notepad (left) and Explorer (right), where present.")
    except ToolError as e:
        return _ok(f"Window arrangement attempted but not fully applied: {e}")


# ---------------------------------------------------------------- media/system
def _sendkey(vk: str, label: str, ctx, args):
    _ps(f"(New-Object -ComObject WScript.Shell).SendKeys([char]{vk})")
    return _ok(label)


def media_control(ctx, args):
    action = str(args.get("action", "")).lower()
    codes = {"play_pause": "0xB3", "play": "0xB3", "pause": "0xB3", "next": "0xB0",
             "previous": "0xB1", "prev": "0xB1", "stop": "0xB2"}
    if action not in codes:
        raise ToolError(f"media_control action must be one of {sorted(codes)}")
    return _sendkey(codes[action], f"Media: {action}.", ctx, args)


def set_volume(ctx, args):
    if args.get("mute") is not None:
        on = "true" if args["mute"] else "false"
        _ps(f"(New-Object -ComObject Shell.Application).ToggleMute(); 'ok'") if args["mute"] else None
        return _ok("Muted." if args["mute"] else "Unmuted (toggle).")
    level = args.get("level")
    if level is None:
        raise ToolError("set_volume needs 'level' (0-100) or mute")
    level = max(0, min(100, int(level)))
    steps = abs(level - 50) // 2  # coarse absolute-ish adjustment around mid-scale
    key = "0xAF" if level > 50 else "0xAE"
    _ps("; ".join([f"(New-Object -ComObject WScript.Shell).SendKeys([char]{key})"] * min(steps, 25)) or "'ok'")
    return _ok(f"Volume adjusted toward {level}% (Windows exposes no absolute API without audio libs).",
               {"level": level})


def set_brightness(ctx, args):
    level = max(0, min(100, int(args.get("level", 50))))
    _ps(f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{level})")
    return _ok(f"Brightness set to {level}%.", {"level": level})


def _system_info_cross():
    import shutil as _sh
    total, used, _ = _sh.disk_usage(str(Path.home()))
    mem = None
    try:
        import ctypes
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS(); m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        mem = {"total_gb": round(m.ullTotalPhys / 1e9, 1), "load_percent": m.dwMemoryLoad}
    except Exception:
        pass
    return {"platform": platform.platform(), "cpu_count": os.cpu_count(),
            "disk_home": {"total_gb": round(total / 1e9, 1), "used_gb": round(used / 1e9, 1)},
            "memory": mem}


def get_system_info(ctx, args):
    info = _system_info_cross()
    if IS_WIN:
        try:
            bat = _json_ps("(Get-CimInstance Win32_Battery | Select-Object EstimatedCharge, BatteryStatus)", 12)
            if bat:
                info["battery"] = bat[0]
        except Exception:
            pass
        try:
            info["uptime_hours"] = round((time.time() - _boot_epoch()) / 3600, 1)
        except Exception:
            pass
    if args.get("include_processes"):
        try:
            rows = _json_ps("Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 10 "
                            "ProcessName, Id, @{n='mem_mb';e={[math]::Round($_.WorkingSet64/1MB,1)}}")
            info["top_processes"] = rows
        except Exception as e:
            info["top_processes_error"] = str(e)
    summ = (f"{info['platform']} · {info['cpu_count']} CPUs · "
            f"disk {info['disk_home']['used_gb']}/{info['disk_home']['total_gb']} GB used"
            + (f" · RAM load {info['memory']['load_percent']}%" if info.get("memory") else "")
            + (f" · battery {info['battery'].get('EstimatedCharge')}%" if info.get("battery") else ""))
    return _ok(summ, info)


def _boot_epoch():
    out = _ps("(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')")
    from datetime import datetime as dt
    return dt.fromisoformat(out).timestamp()


def power_action(ctx, args):
    action = str(args.get("action", "")).lower()
    if action == "lock":
        _ps("rundll32.exe user32.dll,LockWorkStation")
        return _ok("Locked the workstation.")
    if action in ("sleep",):
        _ps("(Add-Type -Namespace W -Name P -MemberDefinition '[DllImport(\"powrprof.dll\")] public static extern bool SetSuspendState(bool h, bool f, bool w);' -PassThru)::SetSuspendState($false,$true,$false)")
        return _ok("Sleeping…")
    if action in ("shutdown", "restart"):
        flag = "/s" if action == "shutdown" else "/r"
        _ps(f"shutdown {flag} /t 20 /c \"JARVIS {action} scheduled - run shutdown /a to abort\"")
        return _ok(f"{action.capitalize()} scheduled in 20s. Run `shutdown /a` to abort.",
                   undo={"tool": "run_shell", "args": {"command": "shutdown /a"}})
    raise ToolError("power_action: lock | sleep | shutdown | restart")


def kill_process(ctx, args):
    pid = args.get("pid")
    name = str(args.get("name") or "")
    if pid:
        _ps(f"Stop-Process -Id {int(pid)} -Force")
        return _ok(f"Killed PID {pid}.")
    if name and re.fullmatch(r"[A-Za-z0-9 _.\-]+", name):
        _ps(f"Get-Process '{name}' -ErrorAction Stop | Stop-Process -Force")
        return _ok(f"Killed {name}.")
    raise ToolError("kill_process needs pid or plain name")


# ---------------------------------------------------------------- input/clipboard
def clipboard_read(ctx, args):
    text = _ps("Get-Clipboard -Raw")
    return _ok("Clipboard read.", {"text": text[:20000]})


def clipboard_write(ctx, args):
    text = str(args.get("text", ""))
    esc = text.replace("'", "''")
    _ps(f"Set-Clipboard -Value '{esc}'")
    return _ok("Clipboard written.", {"chars": len(text)})


def press_keys(ctx, args):
    keys = str(args.get("keys", ""))
    if not keys or len(keys) > 60:
        raise ToolError("press_keys: pass a short SendKeys sequence like '^c' (Ctrl+C), '{ENTER}'")
    esc = keys.replace("'", "''")
    _ps(f"(New-Object -ComObject WScript.Shell).SendKeys('{esc}')")
    return _ok(f"Sent keys {keys!r} to the focused window.")


def type_text(ctx, args):
    text = str(args.get("text", ""))
    if not text:
        raise ToolError("type_text needs text")
    # Paste via clipboard for reliability, then Ctrl+V; restore nothing (documented).
    esc = text.replace("'", "''")
    _ps(f"Set-Clipboard -Value '{esc}'; (New-Object -ComObject WScript.Shell).SendKeys('^v')")
    return _ok(f"Typed {len(text)} chars into the focused window (via clipboard paste).",
               undo={"tool": "press_keys", "args": {"keys": "^z"}})


# ---------------------------------------------------------------- filesystem
def list_files(ctx, args):
    p = resolve_allowed(args.get("path", "."), ctx.settings, must_exist=True)
    if not p.is_dir():
        raise ToolError(f"not a directory: {p}")
    entries = []
    for e in sorted(p.iterdir(), key=lambda x: x.name.lower())[:500]:
        st = e.stat()
        entries.append({"name": e.name, "type": "dir" if e.is_dir() else "file",
                        "size": st.st_size if e.is_file() else None,
                        "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return _ok(f"{len(entries)} entries in {p}.", {"path": str(p), "entries": entries})


def read_file(ctx, args):
    p = resolve_allowed(args["path"], ctx.settings, must_exist=True)
    if not p.is_file():
        raise ToolError("not a file")
    data = p.read_bytes()[:65536]
    return _ok(f"Read {p.name} ({len(data)} bytes).", {"path": str(p), "text": data.decode("utf-8", "replace")})


def inspect_file(ctx, args):
    p = resolve_allowed(args["path"], ctx.settings, must_exist=True)
    st = p.stat()
    return _ok(f"{p.name}: {'dir' if p.is_dir() else st.st_size} bytes.",
               {"path": str(p), "type": "dir" if p.is_dir() else "file", "size": st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime).isoformat()})


def search_files(ctx, args):
    root = resolve_allowed(args.get("path", "."), ctx.settings, must_exist=True)
    pattern = str(args.get("query", "*")).lower()
    hits, seen = [], 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ("node_modules", "__pycache__")]
        for f in files:
            seen += 1
            if seen > 20000:
                break
            if fnmatch.fnmatch(f.lower(), pattern) or pattern.strip("*") in f.lower():
                hits.append(str(Path(dirpath) / f))
                if len(hits) >= 100:
                    break
        if len(hits) >= 100:
            break
    return _ok(f"{len(hits)} match(es) for {pattern!r} under {root}.", {"hits": hits})


def write_file(ctx, args):
    p = resolve_allowed(args["path"], ctx.settings)
    content = str(args.get("content", ""))
    existed, backup = p.exists(), None
    p.parent.mkdir(parents=True, exist_ok=True)
    if existed:
        bdir = ctx.settings.data_dir / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        backup = bdir / f"{p.name}.{datetime.now().strftime('%Y%m%d%H%M%S')}.bak"
        shutil.copy2(p, backup)
    p.write_text(content, encoding="utf-8")
    # Undo hint: restore backup or delete the created file.
    undo_hint = {"tool": "delete_path", "args": {"path": str(p)}} if not existed else \
        {"tool": "run_shell", "args": {"command": f"Copy-Item -LiteralPath '{backup}' -Destination '{p}' -Force"}}
    return _ok(f"{'Overwrote' if existed else 'Created'} {p} ({len(content)} chars).",
               {"path": str(p), "backup": str(backup) if backup else None}, undo=undo_hint)


def move_path(ctx, args):
    src = resolve_allowed(args["src"], ctx.settings, must_exist=True)
    dst = resolve_allowed(args["dst"], ctx.settings)
    if dst.exists() and src.is_dir() and dst.is_dir():
        dst = dst / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return _ok(f"Moved {src.name} → {dst}.", {"src": str(src), "dst": str(dst)},
               undo={"tool": "move_path", "args": {"src": str(dst), "dst": str(src)}})


def delete_path(ctx, args):
    p = resolve_allowed(args["path"], ctx.settings, must_exist=True)
    if IS_WIN:
        # Send to Recycle Bin where possible (recoverable), else unlink.
        kind = "DeleteDirectory" if p.is_dir() else "DeleteFile"
        esc = str(p).replace("'", "''")
        script = ("Add-Type -AssemblyName Microsoft.VisualBasic; "
                  f"[Microsoft.VisualBasic.FileIO.FileSystem]::{kind}('{esc}', 'OnlyErrorDialogs', 'SendToRecycleBin')")
        try:
            _ps(script, timeout=30)
            return _ok(f"Sent {p.name} to the Recycle Bin (recoverable).", {"path": str(p)})
        except ToolError:
            pass
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return _ok(f"Deleted {p.name} (not recoverable).", {"path": str(p)})


def zip_path(ctx, args):
    src = resolve_allowed(args["path"], ctx.settings, must_exist=True)
    out = resolve_allowed(args.get("out") or str(src) + ".zip", ctx.settings)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        if src.is_file():
            z.write(src, src.name)
        else:
            for f in src.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(src.parent))
    return _ok(f"Zipped to {out}.", {"out": str(out)}, undo={"tool": "delete_path", "args": {"path": str(out)}})


# ---------------------------------------------------------------- screen/shell
def screenshot(ctx, args):
    if not IS_WIN:
        raise ToolError("screenshot needs Windows (PowerShell/System.Drawing)")
    shot_dir = ctx.settings.data_dir / "screenshots"
    shot_dir.mkdir(parents=True, exist_ok=True)
    name = f"shot-{datetime.now().strftime('%Y%m%d-%H%M%S')}.png"
    out = shot_dir / name
    script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
        "$g=[System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.X,$b.Y,0,0,$bmp.Size); $bmp.Save('" + str(out).replace("'", "''") + "'); 'ok'")
    _ps(script, timeout=30)
    import base64
    data = base64.b64encode(out.read_bytes()).decode()[:3_500_000]
    return _ok(f"Screenshot saved ({out.stat().st_size} bytes). OCR hook: not configured — "
               "install Tesseract or a vision model and wire it in llm.py.",
               {"file": name, "path": str(out), "image_base64": data,
                "url": f"/api/screenshot/{name}"})


def run_shell(ctx, args):
    cmd = str(args.get("command", "")).strip()
    if not cmd:
        raise ToolError("run_shell needs 'command'")
    check_command(cmd, ctx.settings)  # denylist blocks even when approved
    timeout = min(int(args.get("timeout", ctx.settings.shell_timeout)), 120)
    cwd = resolve_allowed(args.get("cwd", "."), ctx.settings, must_exist=True)
    if IS_WIN:
        exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
        argv = [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", cmd]
    else:
        argv = [os.environ.get("SHELL", "/bin/sh"), "-lc", cmd]
    try:
        p = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return _ok(f"exit {p.returncode} in {cwd}",
                   {"exit_code": p.returncode, "stdout": p.stdout[:20000], "stderr": p.stderr[:8000],
                    "cwd": str(cwd), "command": cmd})
    except subprocess.TimeoutExpired as e:
        return _ok(f"timed out after {timeout}s", {"stdout": (e.stdout or b"")[:2000] if isinstance(e.stdout, bytes) else "",
                                                   "stderr": "timeout", "exit_code": None})


def _schema(props, required):
    return {"type": "object", "properties": props, "required": required}


_STR = {"type": "string"}
REGISTRY = {
    "open_app": ("Launch an app or open an allowed file.", _schema({"name": _STR}, ["name"]), open_app),
    "focus_app": ("Bring an app window to front.", _schema({"name": _STR}, ["name"]), focus_app),
    "close_app": ("Gracefully close an app by process name.", _schema({"name": _STR}, ["name"]), close_app),
    "list_windows": ("List open windows (process, pid, title).", _schema({}, []), list_windows),
    "list_processes": ("Top processes by memory.", _schema({"limit": {"type": "integer"}}, []), list_processes),
    "arrange_windows": ("Arrange notepad left / Explorer right.", _schema({}, []), arrange_windows),
    "media_control": ("Media keys.", _schema({"action": _STR}, ["action"]), media_control),
    "set_volume": ("Adjust volume or mute.", _schema({"level": {"type": "integer"}, "mute": {"type": "boolean"}}, []), set_volume),
    "set_brightness": ("Set screen brightness 0-100.", _schema({"level": {"type": "integer"}}, ["level"]), set_brightness),
    "get_system_info": ("CPU/RAM/disk/battery/uptime snapshot.", _schema({"include_processes": {"type": "boolean"}}, []), get_system_info),
    "power_action": ("lock|sleep|shutdown|restart (20s abort window for shutdown/restart).", _schema({"action": _STR}, ["action"]), power_action),
    "kill_process": ("Force-kill by pid or name. HIGH RISK.", _schema({"pid": {"type": "integer"}, "name": _STR}, []), kill_process),
    "clipboard_read": ("Read clipboard text.", _schema({}, []), clipboard_read),
    "clipboard_write": ("Write clipboard text.", _schema({"text": _STR}, ["text"]), clipboard_write),
    "press_keys": ("Send a SendKeys sequence to the focused window, e.g. ^s for Ctrl+S, {ENTER}.", _schema({"keys": _STR}, ["keys"]), press_keys),
    "type_text": ("Type/paste text into the focused window.", _schema({"text": _STR}, ["text"]), type_text),
    "list_files": ("List a directory inside allowed roots.", _schema({"path": _STR}, []), list_files),
    "read_file": ("Read a text file (<=64KB) inside allowed roots.", _schema({"path": _STR}, ["path"]), read_file),
    "inspect_file": ("Metadata for a path.", _schema({"path": _STR}, ["path"]), inspect_file),
    "search_files": ("Search filenames under a root.", _schema({"query": _STR, "path": _STR}, ["query"]), search_files),
    "write_file": ("Create/write a text file inside allowed roots. Overwrite = HIGH.", _schema({"path": _STR, "content": _STR}, ["path", "content"]), write_file),
    "move_path": ("Move/rename inside allowed roots.", _schema({"src": _STR, "dst": _STR}, ["src", "dst"]), move_path),
    "delete_path": ("Delete (Recycle Bin on Windows). HIGH RISK.", _schema({"path": _STR}, ["path"]), delete_path),
    "zip_path": ("Zip a file/folder inside allowed roots.", _schema({"path": _STR, "out": _STR}, ["path"]), zip_path),
    "screenshot": ("Capture primary screen to PNG (no OCR in MVP).", _schema({}, []), screenshot),
    "run_shell": ("Run PowerShell (Windows) / shell with timeout+cwd. HIGH RISK, always confirmed.", _schema({"command": _STR, "cwd": _STR, "timeout": {"type": "integer"}}, ["command"]), run_shell),
}


def public_schemas():
    return [{"name": n, "description": d, "tier": classify(n, {}, _DummySettings()),
             "parameters": s} for n, (d, s, _) in REGISTRY.items()]


class _DummySettings:
    policy = {"always_confirm_tools": []}


def validate_call(tool: str, args) -> str | None:
    if tool not in REGISTRY:
        return f"unknown tool {tool!r}"
    if not isinstance(args, dict):
        return "args must be an object"
    for req in REGISTRY[tool][1].get("required", []):
        if req not in args or args[req] in (None, ""):
            return f"{tool}: missing required arg {req!r}"
    return None


def preview(tool: str, args: dict) -> str:
    if tool == "run_shell":
        return f"PowerShell> {args.get('command','')}  (cwd: {args.get('cwd','.')})"
    if tool == "delete_path":
        return f"Delete (to Recycle Bin where possible): {args.get('path','')}"
    if tool == "move_path":
        return f"Move: {args.get('src','')}  →  {args.get('dst','')}"
    if tool == "write_file":
        first = str(args.get("content", ""))[:200].replace("\n", "\\n")
        return f"Write {args.get('path','')}:\n{first}" + ("…" if len(str(args.get('content',''))) > 200 else "")
    if tool == "power_action":
        return f"Power action: {args.get('action','')}"
    if tool == "kill_process":
        return f"Kill process: {args.get('pid') or args.get('name','')}"
    return f"{tool}({json.dumps(args, default=str)[:300]})"
