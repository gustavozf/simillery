#!/usr/bin/env bash
# Build the UI, then start Simillery. Extra arguments go to the engine (e.g. ./run.sh --port 48000 --no-browser).
set -euo pipefail
cd "$(dirname "$0")"

# Simillery keeps its own Python environment in backend/.venv, even when the shell points uv elsewhere
export UV_PROJECT_ENVIRONMENT="$PWD/backend/.venv"
unset VIRTUAL_ENV

# Node from frontend/.node-version via fnm, when fnm is installed
if command -v fnm >/dev/null 2>&1; then
  eval "$(fnm env --shell bash)"
  fnm use --install-if-missing --silent-if-unchanged "$(cat frontend/.node-version)"
fi
command -v npm >/dev/null || { echo "npm not found: install Node (e.g. 'fnm install 22')" >&2; exit 1; }
command -v uv >/dev/null || { echo "uv not found: see https://docs.astral.sh/uv/" >&2; exit 1; }

cd frontend
# install packages only on first run or when package-lock.json changed
if [ ! -d node_modules ] || [ package-lock.json -nt node_modules ]; then
  npm install
  touch node_modules
fi
npm run build
cd ../backend

exec uv run simillery "$@"
