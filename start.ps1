# JARVIS one-command dev startup (Windows 11 / PowerShell 5.1+). Zero dependencies beyond Python 3.10+.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command py -ErrorAction SilentlyContinue).Source }
if (-not $py) {
    Write-Host "Python not found. Install Python 3.10+ from https://www.python.org/downloads/ and re-run." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example (daemon token auto-generates on first run)."
}

$port = 8765
if ($env:JARVIS_PORT) { $port = [int]$env:JARVIS_PORT }
elseif ((Test-Path ".env") -and (Select-String -Path ".env" -Pattern "^JARVIS_PORT=(\d+)" -Quiet)) {
    $port = [int](Select-String -Path ".env" -Pattern "^JARVIS_PORT=(\d+)").Matches.Groups[1].Value
}
if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host ("Port " + $port + " is already in use - JARVIS may already be running at http://127.0.0.1:" + $port) -ForegroundColor Yellow
    exit 1
}

$env:PYTHONPATH = Join-Path $PSScriptRoot "services\daemon"
Write-Host ("Starting JARVIS daemon on http://127.0.0.1:" + $port + "  (Ctrl+C stops)") -ForegroundColor Cyan
$proc = Start-Process $py -ArgumentList "-m","jarvis_daemon.server" -WorkingDirectory $PSScriptRoot -PassThru -NoNewWindow
Start-Sleep -Seconds 1
Start-Process ("http://127.0.0.1:" + $port)
try { Wait-Process -Id $proc.Id }
finally { if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } }
