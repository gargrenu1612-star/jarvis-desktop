"""Built-in starter workflows. Each returns declarative steps; execution goes
through the same tier/approval engine as chat tool calls."""
from __future__ import annotations
from datetime import datetime
from pathlib import Path

from .policy import resolve_allowed

CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi", ".dmg", ".pkg"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a"},
    "Video": {".mp4", ".mkv", ".mov", ".avi", ".webm"},
}


def workspace_cleanup_plan(settings, folder: str | None = None) -> list[dict]:
    """Dry-run-friendly plan: [{src, dst}] grouping Downloads into dated folders."""
    base = resolve_allowed(folder or str(Path.home() / "Downloads"), settings, must_exist=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    plan = []
    for f in sorted(base.iterdir()):
        if not f.is_file() or f.name.startswith("."):
            continue
        cat = next((k for k, exts in CATEGORIES.items() if f.suffix.lower() in exts), "Other")
        plan.append({"src": str(f), "dst": str(base / cat / stamp / f.name), "category": cat})
    return plan


def workflow_steps(workflow_id: str, settings, dry_run: bool = True) -> dict:
    if workflow_id == "focus_mode":
        notes = settings.project_root / "data" / "focus-notes.txt"
        steps = [
            {"tool": "set_volume", "args": {"mute": True}},
            {"tool": "write_file", "args": {"path": str(notes),
             "content": f"Focus session — {datetime.now().isoformat()}\n\nGoals:\n- \n\nNotes:\n"}},
            {"tool": "open_app", "args": {"name": "notepad"}},
            {"tool": "open_app", "args": {"name": str(notes)}},
            {"tool": "arrange_windows", "args": {}},
        ]
        return {"id": workflow_id, "title": "Focus Mode", "dry_run": False, "steps": steps,
                "note": "Mutes output, creates/opens focus notes, opens the editor, arranges windows."}
    if workflow_id == "workspace_cleanup":
        plan = workspace_cleanup_plan(settings)
        if dry_run:
            return {"id": workflow_id, "title": "Workspace Cleanup", "dry_run": True,
                    "steps": [], "preview_moves": plan,
                    "note": f"Preview only: {len(plan)} file(s) would move into dated category folders. Re-run with dry_run=false to execute."}
        steps = [{"tool": "move_path", "args": {"src": m["src"], "dst": m["dst"]}} for m in plan]
        return {"id": workflow_id, "title": "Workspace Cleanup", "dry_run": False, "steps": steps,
                "note": f"Moving {len(plan)} file(s). Each move is undoable from its action card."}
    if workflow_id == "system_diagnostics":
        return {"id": workflow_id, "title": "System Diagnostics", "dry_run": False,
                "steps": [{"tool": "get_system_info", "args": {"include_processes": True}},
                          {"tool": "list_processes", "args": {"limit": 10}}],
                "note": "Read-only CPU/RAM/disk/battery/top-process summary."}
    raise KeyError(workflow_id)


WORKFLOWS = [
    {"id": "focus_mode", "title": "Focus Mode",
     "description": "Mute, open editor + focus notes, arrange windows."},
    {"id": "workspace_cleanup", "title": "Workspace Cleanup",
     "description": "Organise Downloads into dated category folders (dry-run preview first)."},
    {"id": "system_diagnostics", "title": "System Diagnostics",
     "description": "CPU/RAM/disk/battery/top-process summary."},
]
