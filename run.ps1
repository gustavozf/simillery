# Windows: build the UI, then start Simillery. Extra arguments go to the engine (e.g. --port 48000 --no-browser).
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tools.ps1')

Push-Location (Join-Path $PSScriptRoot 'frontend')
try {
  # install packages only on first run or when package-lock.json changed
  if (-not (Test-Path node_modules) -or (Get-Item package-lock.json).LastWriteTime -gt (Get-Item node_modules).LastWriteTime) {
    Run npm install
    (Get-Item node_modules).LastWriteTime = Get-Date
  }
  Run npm run build
  Set-Location (Join-Path $PSScriptRoot 'backend')
  Run uv run simillery @args
} finally { Pop-Location }
