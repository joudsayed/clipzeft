#!/usr/bin/env bash
# Starts Clipzeft and opens it in your browser. Keep this window open while you use it.
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  echo "Clipzeft isn't set up yet. Run: bash setup.sh"
  exit 1
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
exec .venv/bin/python -m app "$@"
