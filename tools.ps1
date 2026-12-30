# Shared by setup.ps1 and run.ps1: finds uv and Node, and stops when a program fails.

# Simillery keeps its own Python environment in backend\.venv, even when the shell points uv elsewhere
$env:UV_PROJECT_ENVIRONMENT = Join-Path (Join-Path $PSScriptRoot 'backend') '.venv'
Remove-Item Env:VIRTUAL_ENV -ErrorAction SilentlyContinue

function Run {
  $program = $args[0]
  $rest = @($args | Select-Object -Skip 1)  # an array even for one argument, or it is passed letter by letter
  & $program @rest
  if ($LASTEXITCODE -ne 0) { throw "'$args' failed (exit code $LASTEXITCODE)" }
}

# Node from frontend\.node-version via fnm, when fnm is installed
if (Get-Command fnm -ErrorAction SilentlyContinue) {
  fnm env --shell powershell | Out-String | Invoke-Expression
  Run fnm use --install-if-missing --silent-if-unchanged (Get-Content (Join-Path (Join-Path $PSScriptRoot 'frontend') '.node-version'))
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'npm not found. Install Node 22, e.g.: winget install OpenJS.NodeJS.LTS' }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'uv not found. Install it: winget install astral-sh.uv' }
