"""Provider-agnostic LLM adapter + offline intent router fallback.

Providers: Ollama (local) and any OpenAI-compatible endpoint, both via env vars.
The model must reply with strict JSON: {"reply": str, "tool_calls": [{"tool","args"}]}
Malformed output is retried once with a correction prompt (see agent.py).
When no provider is reachable, route_intent() gives a deterministic offline MVP brain.
"""
from __future__ import annotations
import json, re, urllib.request, urllib.error
from datetime import datetime

from .tools import REGISTRY, validate_call

SYSTEM = """You are JARVIS, a local Windows assistant. Reply with ONLY JSON:
{"reply": "<short user-facing text>", "tool_calls": [{"tool": "<name>", "args": {...}}]}
Use tool_calls only when an action on the PC is needed. Never invent tool names.
Available tools:
""" + "\n".join(f"- {n}: {d} params={s['properties'].keys()}" for n, (d, s, _) in REGISTRY.items())


class LLMUnavailable(RuntimeError):
    pass


def _post(url, payload, headers=None, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _parse(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?|```$", "", content, flags=re.M).strip()
    try:
        obj = json.loads(content)
    except Exception:
        m = re.search(r"\{.*\}", content, flags=re.S)
        if not m:
            raise ValueError("no JSON object in model reply")
        obj = json.loads(m.group(0))
    calls = obj.get("tool_calls") or []
    errs = [e for e in (validate_call(c.get("tool", ""), c.get("args", {})) for c in calls if isinstance(c, dict)) if e]
    if errs:
        raise ValueError("; ".join(errs))
    return {"reply": str(obj.get("reply", "")), "tool_calls": calls}


def llm_decide(settings, messages) -> dict:
    """messages: [{role, content}]. Returns {reply, tool_calls, provider} or raises LLMUnavailable."""
    prov = settings.provider
    errors = []
    if prov in ("auto", "ollama"):
        try:
            data = _post(settings.ollama_host.rstrip("/") + "/api/chat",
                         {"model": settings.ollama_model, "stream": False,
                          "messages": [{"role": "system", "content": SYSTEM}] + messages,
                          "options": {"temperature": 0.2}})
            return {**_parse(data["message"]["content"]), "provider": f"ollama:{settings.ollama_model}"}
        except Exception as e:
            errors.append(f"ollama: {e}")
            if prov == "ollama":
                raise LLMUnavailable("; ".join(errors))
    if prov in ("auto", "openai") and settings.openai_api_key:
        try:
            data = _post(settings.openai_base_url + "/chat/completions",
                         {"model": settings.openai_model, "temperature": 0.2,
                          "response_format": {"type": "json_object"},
                          "messages": [{"role": "system", "content": SYSTEM}] + messages},
                         headers={"Authorization": f"Bearer {settings.openai_api_key}"})
            return {**_parse(data["choices"][0]["message"]["content"]),
                    "provider": f"openai-compatible:{settings.openai_model}"}
        except Exception as e:
            errors.append(f"openai: {e}")
            if prov == "openai":
                raise LLMUnavailable("; ".join(errors))
    raise LLMUnavailable("; ".join(errors) or "no provider configured/reachable")


# ---------------------------------------------------------------- offline router
def route_intent(text: str) -> dict:
    """Deterministic no-model brain so the MVP works end-to-end offline."""
    t = text.strip()
    low = t.lower()

    def call(tool, args=None):
        return {"reply": "", "tool_calls": [{"tool": tool, "args": args or {}}], "provider": "local-intent-router"}

    if re.search(r"\b(focus mode|deep work|do not disturb)\b", low):
        return {"reply": "Focus Mode workflow — review the steps, then run.", "provider": "local-intent-router",
                "workflow": "focus_mode"}
    if "cleanup" in low or "clean up" in low or ("organise" in low or "organize" in low) and "download" in low:
        return {"reply": "Workspace Cleanup — dry-run preview first; nothing moves yet.",
                "provider": "local-intent-router", "workflow": "workspace_cleanup"}
    if re.search(r"\b(diagnostic|diagnostics|system info|how much ram|how much disk|cpu|battery)\b", low):
        r = call("get_system_info", {"include_processes": True})
        r["reply"] = "Running system diagnostics."
        return r
    if "screenshot" in low or "take a picture" in low:
        return call("screenshot")
    if "list" in low and "window" in low:
        return call("list_windows")
    if "top process" in low or "running process" in low:
        return call("list_processes", {"limit": 15})
    m = re.search(r"(?:open|launch|start)\s+(.+)", low)
    if m and not re.search(r"\b(url|website|page)\b", low):
        return call("open_app", {"name": m.group(1).strip(" .!?")})
    m = re.search(r"(?:close|quit)\s+(.+)", low)
    if m:
        return call("close_app", {"name": m.group(1).strip(" .!?").replace(".exe", "")})
    if re.search(r"\b(volume up|turn.*up|louder)\b", low):
        return call("set_volume", {"level": 75})
    if re.search(r"\b(volume down|quieter|turn.*down)\b", low):
        return call("set_volume", {"level": 25})
    if re.search(r"\b(mute|silence)\b", low):
        return call("set_volume", {"mute": True})
    m = re.search(r"volume (?:to|at) (\d+)", low)
    if m:
        return call("set_volume", {"level": int(m.group(1))})
    if "lock" in low and ("pc" in low or "screen" in low or "computer" in low):
        return call("power_action", {"action": "lock"})
    m = re.search(r"(?:list|show) files?(?: in)?\s*(.+)?$", low)
    if "files" in low and ("list" in low or "show" in low):
        path = (m.group(1) or "").strip(" .!?") if m else ""
        return call("list_files", {"path": path or "."})
    m = re.search(r"type (.+)", t, flags=re.I)
    if m:
        return call("type_text", {"text": m.group(1).strip(' "')})
    if re.search(r"\b(time|date|what day)\b", low) and len(low) < 40:
        return {"reply": f"It's {datetime.now().strftime('%A %d %B %Y, %H:%M')}.",
                "tool_calls": [], "provider": "local-intent-router"}
    if re.search(r"\b(hello|hi|hey)\b", low) and len(low) < 30:
        return {"reply": "At your service. Try: “open notepad”, “screenshot”, “diagnostics”, "
                         "“list windows”, or run Focus Mode / Cleanup from the chips.",
                "tool_calls": [], "provider": "local-intent-router"}
    return {"reply": "I don't have a model reachable right now, so I'm on the offline intent router. "
                     "I can open apps, screenshot, list files/windows, volume, diagnostics, Focus Mode and "
                     "Downloads cleanup. For open-ended chat start Ollama (`ollama serve`, model "
                     f"{'qwen2.5:3b'}) or set OPENAI_API_KEY in .env.",
            "tool_calls": [], "provider": "local-intent-router"}
