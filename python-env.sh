# Shared by setup.sh and run.sh: which Python environment to use. Expects to be in the repo folder.

# Simillery keeps its own Python environment in backend/.venv, even when the shell points uv elsewhere
export UV_PROJECT_ENVIRONMENT="$PWD/backend/.venv"
unset VIRTUAL_ENV

# On drives that are not in a Mac format (exFAT, for example) macOS puts a hidden "._" file next to every file, and
# Python packages can't be installed there. Then the environment goes to the home folder; everything else stays here.
# shortcut: two copies of the repo on such drives share it, and uv switches it over at each start; add the path if that is slow
if [ "$(uname)" = Darwin ]; then
  touch backend/.probe && xattr -w simillery 1 backend/.probe || true
  if [ -e backend/._.probe ]; then
    export UV_PROJECT_ENVIRONMENT="$HOME/.local/share/simillery/venv"
    echo "Python libraries are kept in $UV_PROJECT_ENVIRONMENT, because this drive can't hold them."
  fi
  rm -f backend/.probe backend/._.probe
fi
