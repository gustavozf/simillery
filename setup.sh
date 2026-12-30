#!/usr/bin/env bash
# One-time setup: Python and Node libraries, the UI build, the Qdrant Docker image and container,
# the data folder with its database, and the AI models. Safe to run again. Then start the app with ./run.sh
set -euo pipefail
cd "$(dirname "$0")"
step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# Simillery keeps its own Python environment in backend/.venv, even when the shell points uv elsewhere
export UV_PROJECT_ENVIRONMENT="$PWD/backend/.venv"
unset VIRTUAL_ENV

step "Checking tools"
command -v uv >/dev/null || { echo "uv not found. Install it: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2; exit 1; }
if command -v fnm >/dev/null 2>&1; then
  eval "$(fnm env --shell bash)"
  fnm use --install-if-missing --silent-if-unchanged "$(cat frontend/.node-version)"
fi
command -v npm >/dev/null || { echo "npm not found. Install Node 22, e.g.: fnm install 22" >&2; exit 1; }
echo "uv $(uv --version | cut -d' ' -f2), node $(node --version)"

step "Python libraries (backend/.venv)"
(cd backend && uv sync --locked)

step "UI libraries and build"
(cd frontend && npm ci && npm run build)

step "Docker image for Qdrant"
if command -v docker >/dev/null 2>&1; then
  if ! docker info >/dev/null 2>&1 && [ "$(uname)" = Darwin ]; then
    echo "Starting Docker Desktop..."
    open -a Docker || true
    for _ in $(seq 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
  fi
  if docker info >/dev/null 2>&1; then
    docker pull qdrant/qdrant:latest
  else
    echo "Docker is installed but not running. Start Docker Desktop and run ./setup.sh again." >&2; exit 1
  fi
else
  echo "Docker not found. Install Docker Desktop, or clear the vector database URL in Settings to use the embedded store." >&2
  echo "Continuing: the next step works only if that URL is empty (embedded store)." >&2
fi

step "Data folder, databases and AI models (first run downloads about 2 GB)"
(cd backend && uv run simillery --setup "$@")

chmod +x Simillery.command  # git on some drives does not keep this
if [ "$(uname)" = Linux ]; then
  step "Simillery in the applications menu"
  apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$apps"
  # an interactive shell, so that uv and node are found where your terminal finds them
  cat > "$apps/simillery.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Simillery
Comment=Search your photos and videos by what is in them
Exec=bash -ic "bash '$PWD/Simillery.command'"
Icon=$PWD/frontend/public/favicon.png
Terminal=true
Categories=Graphics;Photography;
EOF
fi

step "Done. Start Simillery with ./run.sh, from the applications menu (Linux), or by double-clicking Simillery.command (macOS)"
