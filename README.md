# JARVIS — local-first desktop AI assistant (MVP)

A clean re-architecture alongside the original PySide JARVIS in `..\Default Project\jarvis\`
(left untouched). Rule #1: **no OS commands in browser JS** — the HUD talks only to a
token-authenticated Python daemon on `127.0.0.1`, which owns all OS interaction.

## File tree

```
jarvis-desktop/
├── start.ps1 / start.cmd          one-command dev startup (Windows 11 / PowerShell)
├── launch_jarvis.py               windowless (pythonw) double-click launcher — no console
├── install_desktop_shortcut.ps1   puts the JARVIS icon shortcut on your Desktop
├── assets/                        jarvis.ico / jarvis.png + make_icon.py (Pillow)
├── .env.example                   copy to .env (keys, port, provider — never commit .env)
├── config/
│   └── policy.example.json        allowed roots, denylists, tiers, limits
├── packages/schemas/
│   └── tools.schema.json          wire shapes (ChatRequest / ToolCall / ActionCard / tiers)
├── services/daemon/jarvis_daemon/
│   ├── server.py                  127.0.0.1 HTTP daemon, auth, routes, serves UI
│   ├── agent.py                   decide→validate→execute, approvals, plans, pause/abort
│   ├── llm.py                     Ollama + OpenAI-compatible adapters (strict JSON, 1 retry),
│   │                              offline deterministic intent-router fallback
│   ├── tools.py                   26 tools: apps/windows, media, files, shell, screenshot…
│   ├── workflows.py               Focus Mode · Workspace Cleanup · System Diagnostics
│   ├── policy.py                  tiers, path/command policy, secret redaction
│   ├── audit.py                   append-only JSONL audit log (data/audit.jsonl)
│   └── config.py                  .env + env + policy loading, token generation
├── apps/ui/                       dark HUD (served by daemon; Tauri/Electron-ready)
│   ├── index.html  app.css  app.js
└── tests/test_smoke.py            end-to-end API tests (auth, tiers, approvals, denylist…)
```

## Install & run (exact steps)

Prereqs: Windows 11 + PowerShell, Python 3.10+ (`python --version`). **No pip installs** — stdlib only.

Get the app: download the ZIP from this repo's **Releases** (or green **Code → Download ZIP**)
and unzip it — or clone if you have Git:

```powershell
git clone https://github.com/gargrenu1612-star/jarvis-desktop.git
```

```powershell
cd path\to\jarvis-desktop   # folder you unzipped / cloned into
.\start.ps1            # creates .env, starts daemon on 127.0.0.1:8765, opens the HUD
# or: .\start.cmd
```

**No console window (recommended):** run `.\install_desktop_shortcut.ps1` once to put a
**JARVIS** shortcut (reactor-core icon, `assets\jarvis.ico`) on your Desktop. Double-clicking
it launches via `pythonw` — no command-prompt window — and opens the HUD in your browser.
Stop it via Task Manager (`pythonw.exe`) or the HUD's Pause/Abort controls; errors (if any)
land in `data\launcher.log`. Icon source/regenerator: `assets\make_icon.py` (needs Pillow).

Optional real LLM brain (otherwise the offline intent router runs — `open notepad`,
`screenshot`, `diagnostics`, `list windows`, volume, typing… all work with no model):

```powershell
# Ollama (local, free):  ollama pull qwen2.5:3b   then just restart start.ps1
# or cloud/OpenAI-compatible — set in .env: JARVIS_PROVIDER=openai, OPENAI_API_KEY=…, OPENAI_MODEL=…
```

Verify without a browser:

```powershell
$env:PYTHONPATH=".\services\daemon"; python -m unittest discover -s tests -v
```

Token: blank `JARVIS_AUTH_TOKEN` → daemon generates `data/token.txt` and serves it to the
loopback UI via `/config.js`. CLI callers read the same file:
`curl -H "X-Jarvis-Token: $(gc data\token.txt)" http://127.0.0.1:8765/api/tools`

## UI

Single-screen HUD: top bar (connection dot, provider badge, **Pause All Actions** kill-switch,
Abort, Inspector, settings) · streaming feed with **action cards** (tool, args, preview,
status, Approve/Deny, Undo/Retry) · bottom input (📎 text attachments, 🎤 push-to-talk where
supported, `Chat | Plan | Auto-Safe` modes, quick chips) · collapsible right **Inspector**
(workflows, policy, live audit log). **Ctrl+K / Alt+Space** opens the command palette
(Windows may reserve Alt+Space for the window menu — Ctrl+K always works).
The UI is dependency-free vanilla JS in a Vite-style layout so it can be wrapped unchanged
in **Tauri** (frameless translucent window) or replaced by React later; the daemon API is the contract.

## Safety model

| Tier | Examples | Chat / Plan | Auto-Safe |
|---|---|---|---|
| read | list windows/files, system info, screenshot | auto | auto |
| low | open app, volume/media, clipboard, new file, move (no overwrite) | approval card | auto |
| high | delete, kill process, power, arbitrary shell, overwrite | **approval card, always** | **approval card, always** |

Plan mode executes nothing until you press *Execute plan* (high-risk steps still stop for their own card).
Path allowlist (`~/`, project) + denylist (`C:\Windows`, `.env`, `token.txt`…), shell-command denylist
(blocks even when approved), secret redaction in logs, append-only `data/audit.jsonl` with
undo hints (moves write reverse-moves, deletes go to the Recycle Bin, overwrites back up first).

## Built-in workflows

1. **Focus Mode** — mute, create+open focus notes in Notepad, arrange windows left/right.
2. **Workspace Cleanup** — previews grouping `~/Downloads` into dated category folders; executes only on confirm, each move undoable.
3. **System Diagnostics** — CPU/RAM/disk/battery/uptime + top processes (read-only).

## API (all `/api/*` need `X-Jarvis-Token` except `/api/health`)

`POST /api/chat {message, mode}` · `POST /api/tools/invoke {tool, args, mode, approved}` ·
`POST /api/approvals/{id}/approve|deny` · `POST /api/plans/{id}/execute` ·
`POST /api/workflows/{id}/run {dry_run}` · `POST /api/pause {paused}` · `POST /api/abort` ·
`GET /api/tools|policy|workflows|audit|windows|system`

## Troubleshooting

| Symptom | Fix |
|---|---|
| Port 8765 in use | Set `JARVIS_PORT` in `.env` to a free port, re-run `start.ps1`. |
| 401 in HUD | Click ⚙ and paste the token from `data/token.txt` (or set `JARVIS_AUTH_TOKEN` in `.env`). |
| Replies say “offline intent router” | Expected with no model; start Ollama or set `OPENAI_*` in `.env`. |
| A tool says “needs Windows/PowerShell” | Win-only tools (volume keys, screenshot…) degrade on other OSes; files/shell/workflows are cross-platform. |
| Nothing launches | Check the action card's error + `data/audit.jsonl`; confirm the app name is plain (e.g. `notepad`, `chrome`). |
| PowerShell execution blocked | `start.cmd` already passes `-ExecutionPolicy Bypass` for the daemon's own scripts. |

## Known MVP limits (next steps)

Screenshot has no OCR/vision wired (hook documented in `tools.py`); volume is key-press based
(no absolute API without an audio lib); voice is browser push-to-talk/TTS with the daemon voice
loop left as a clean seam in `llm.py`/`server.py`; no native Tauri shell yet (UI is ready for it);
Alt+Space may be OS-reserved. None of these block the end-to-end loop: HUD → daemon → tiers/approvals → OS tools → audit.
