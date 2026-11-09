#!/usr/bin/env bash
# Clipzeft setup. Safe to run again any time (it skips what's already installed).
set -euo pipefail
cd "$(dirname "$0")"

step() { printf "\n\033[1;36m==>\033[0m \033[1m%s\033[0m\n" "$*"; }
note() { printf "    %s\n" "$*"; }
fail() { printf "\n\033[1;31m✗ %s\033[0m\n" "$*"; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || fail "Clipzeft runs on macOS."
[[ "$(uname -m)" == "arm64" ]] || fail "Clipzeft needs an Apple Silicon Mac (M1 or newer)."

# 1. Homebrew --------------------------------------------------------------
for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if ! command -v brew >/dev/null 2>&1 && [[ -x $p ]]; then eval "$($p shellenv)"; fi
done
if ! command -v brew >/dev/null 2>&1; then
  step "Installing Homebrew (it asks for your Mac password; the cursor won't move while you type it)"
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  eval "$(/opt/homebrew/bin/brew shellenv)"
  if ! grep -q 'brew shellenv' "$HOME/.zprofile" 2>/dev/null; then
    echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> "$HOME/.zprofile"
  fi
fi

# 2. Tools -----------------------------------------------------------------
step "Checking ffmpeg (video), uv (Python) and deno (needed for YouTube downloads)"
for tool in ffmpeg uv deno; do
  # Only install what's missing, so re-running setup never upgrades tools behind your back.
  if brew list --formula "$tool" >/dev/null 2>&1; then note "$tool is installed"; else brew install "$tool"; fi
done

# 3. Python environment ----------------------------------------------------
step "Setting up Python 3.12 and the app's packages (the first run takes a few minutes)"
uv venv --python 3.12 --allow-existing .venv
uv pip install --python .venv/bin/python -r requirements.txt
uv pip install --python .venv/bin/python --upgrade "yt-dlp[default]"  # YouTube changes often; keep it fresh

# 4. Whisper model ---------------------------------------------------------
step "Downloading the Whisper transcription model (one time only)"
.venv/bin/python -m app.cli download-model || note "Model download failed. It will retry automatically on your first video."

# 5. Claude Code -----------------------------------------------------------
export PATH="$HOME/.local/bin:$PATH"
if ! command -v claude >/dev/null 2>&1; then
  step "Claude Code isn't installed"
  read -r -p "    Install it now? [Y/n] " answer
  if [[ ! "$answer" =~ ^[Nn] ]]; then
    curl -fsSL https://claude.ai/install.sh | bash
    export PATH="$HOME/.local/bin:$PATH"
  else
    note "Install later with:  curl -fsSL https://claude.ai/install.sh | bash"
  fi
fi
if command -v claude >/dev/null 2>&1; then
  if claude auth status 2>/dev/null | grep -q '"loggedIn": true'; then
    note "Claude Code is installed and logged in."
  else
    step "Log in to Claude Code"
    note "Run  claude  in Terminal, sign in with your Claude account, then type /exit."
  fi
fi

chmod +x start.sh "Clipzeft.command" 2>/dev/null || true

# 6. Health check ----------------------------------------------------------
step "Health check"
.venv/bin/python -m app.cli doctor || true

printf "\n\033[1;32mSetup finished.\033[0m Start the app with:  bash start.sh   (or double-click \"Clipzeft.command\")\n\n"
