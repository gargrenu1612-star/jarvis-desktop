"""Tiered permissions, path/command policy, secret redaction."""
from __future__ import annotations
import os, re
from pathlib import Path

# tool -> base tier. write_file/move_path upgrade to high when overwriting.
TIERS = {
    "list_windows": "read", "list_processes": "read", "get_system_info": "read",
    "list_files": "read", "read_file": "read", "search_files": "read",
    "inspect_file": "read", "screenshot": "read", "clipboard_read": "read",
    "open_app": "low", "focus_app": "low", "close_app": "low",
    "media_control": "low", "set_volume": "low", "set_brightness": "low",
    "clipboard_write": "low", "type_text": "low", "press_keys": "low",
    "write_file": "low", "move_path": "low", "zip_path": "low", "arrange_windows": "low",
    "delete_path": "high", "kill_process": "high", "power_action": "high",
    "run_shell": "high",
}
READ_TOOLS = {t for t, v in TIERS.items() if v == "read"}


def classify(tool: str, args: dict, settings) -> str:
    if tool in settings.policy.get("always_confirm_tools", []):
        return "high"
    tier = TIERS.get(tool, "high")  # unknown tools default to high
    dst = args.get("dst") or args.get("path_out") or args.get("destination")
    if tool == "write_file" and Path(args.get("path", "")).exists():
        return "high"  # overwriting an existing file
    if tool == "move_path" and dst and Path(dst).exists():
        return "high"
    return tier


def needs_approval(tool: str, args: dict, mode: str, settings) -> bool:
    tier = classify(tool, args, settings)
    if tier == "read":
        return False
    if tier == "high":
        return True
    return mode not in settings.policy.get("low_risk_auto_in_modes", ["auto-safe"])


_SECRET_RES = [
    re.compile(r"(sk-[A-Za-z0-9_-]{8,})"),
    re.compile(r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*\S+"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._-]{8,}"),
]


def redact(obj):
    if isinstance(obj, str):
        s = obj
        for r in _SECRET_RES:
            s = r.sub(lambda m: (m.group(1) + "***" if m.lastindex and m.lastindex > 1 else "***"), s)
        return s[:4000]
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


class PolicyError(PermissionError):
    pass


def _expand(p: str, settings) -> Path:
    p = os.path.expandvars(os.path.expanduser(str(p)))
    path = Path(p)
    if not path.is_absolute():
        path = settings.project_root / path
    return path.resolve()


def allowed_roots(settings) -> list[Path]:
    roots = settings.policy.get("allowed_roots", ["~", "."])
    return [_expand(r, settings) for r in roots]


def resolve_allowed(path: str, settings, must_exist: bool = False) -> Path:
    if not path or not str(path).strip():
        raise PolicyError("empty path")
    p = _expand(path, settings)
    if p.name in [d.lower() for d in settings.policy.get("denied_filenames", [])]:
        raise PolicyError(f"denied filename: {p.name}")
    for d in settings.policy.get("denied_paths", []):
        dp = _expand(d, settings)
        if p == dp or dp in p.parents:
            raise PolicyError(f"path is denylisted: {p}")
    roots = allowed_roots(settings)
    if not any(p == r or r in p.parents for r in roots):
        raise PolicyError(f"path outside allowed roots: {p} (allowed: {[str(r) for r in roots]})")
    if must_exist and not p.exists():
        raise PolicyError(f"path does not exist: {p}")
    return p


def check_command(cmd: str, settings) -> None:
    low = cmd.lower()
    for bad in settings.policy.get("command_denylist", []):
        if bad.lower() in low:
            raise PolicyError(f"command matches denylist entry {bad!r} — blocked even with approval")
