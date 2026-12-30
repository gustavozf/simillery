# Windows: one-time setup, the same steps as setup.sh. Safe to run again.
#   powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = 'Stop'
function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

Step 'Checking tools'
. (Join-Path $PSScriptRoot 'tools.ps1')

function Test-Docker {
  $ErrorActionPreference = 'Continue'  # older PowerShell takes a warning from docker for an error
  docker info *> $null
  $LASTEXITCODE -eq 0
}

Push-Location (Join-Path $PSScriptRoot 'backend')
try {
  Step 'Python libraries (backend\.venv)'
  Run uv sync --locked

  Step 'UI libraries and build'
  Set-Location (Join-Path $PSScriptRoot 'frontend')
  Run npm ci
  Run npm run build

  Step 'Docker image for Qdrant'
  if (Get-Command docker -ErrorAction SilentlyContinue) {
    $desktop = "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Docker) -and (Test-Path $desktop)) {
      Write-Host 'Starting Docker Desktop...'
      Start-Process $desktop
      for ($i = 0; $i -lt 60 -and -not (Test-Docker); $i++) { Start-Sleep 2 }
    }
    if (-not (Test-Docker)) { throw 'Docker is installed but not running. Start Docker Desktop and run setup.ps1 again.' }
    Run docker pull qdrant/qdrant:latest
  } else {
    Write-Host 'Docker not found. Install Docker Desktop, or clear the vector database URL in Settings to use the embedded store.'
    Write-Host 'Continuing: the next step works only if that URL is empty (embedded store).'
  }

  Step 'Data folder, databases and AI models (first run downloads about 2 GB)'
  Set-Location (Join-Path $PSScriptRoot 'backend')
  Run uv run simillery --setup @args
} finally { Pop-Location }

Step 'Done. Start Simillery by double-clicking Simillery.cmd'
