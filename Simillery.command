#!/usr/bin/env bash
# Double-click to start Simillery (macOS; on Linux, setup.sh puts it in the applications menu). Closing the window stops it.
bash "$(dirname "$0")/run.sh" || read -rp "Simillery stopped with an error. Press Enter to close."
