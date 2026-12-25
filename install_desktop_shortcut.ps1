# Creates a "JARVIS" Desktop shortcut that launches with pythonw (no console window).
# Safe to re-run. Works from any extracted/cloned copy of this repo.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { $python = (Get-Command py -ErrorAction SilentlyContinue).Source }
if (-not $python) {
    Write-Host "Python not found. Install Python 3.10+ from https://www.python.org/downloads/ and re-run." -ForegroundColor Red
    exit 1
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = (Get-Command pythonw -ErrorAction Stop).Source }

$icon = Join-Path $root "assets\jarvis.ico"
$launcher = Join-Path $root "launch_jarvis.py"
if (-not (Test-Path $icon)) { throw "Icon not found: $icon (run from the extracted jarvis-desktop folder)" }
if (-not (Test-Path $launcher)) { throw "Launcher not found: $launcher" }

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "JARVIS.lnk"
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnkPath)
$sc.TargetPath = $pythonw
$sc.Arguments = '"' + $launcher + '"'
$sc.WorkingDirectory = $root
$sc.IconLocation = $icon + ",0"
$sc.Description = "JARVIS - local-first AI assistant (launches without a console window)"
$sc.WindowStyle = 7
$sc.Save()

Write-Host "Created desktop shortcut: $lnkPath" -ForegroundColor Green
Write-Host "Double-click JARVIS on your Desktop - no command prompt appears; the HUD opens in your browser."
Write-Host "Stop it any time via Task Manager (pythonw.exe), or the HUD's Pause/Abort controls."
