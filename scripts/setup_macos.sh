#!/bin/bash
# One-time setup on macOS: Homebrew packages + Python virtual environment.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v brew >/dev/null; then
  echo "Homebrew is required: https://brew.sh" >&2; exit 1
fi

echo "==> ArgyllCMS (meter driver: spotread)"
brew list argyll-cms >/dev/null 2>&1 || brew install argyll-cms
echo "==> ffmpeg (USB pattern files)"
brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg
echo "==> Optional tools for experimental Dolby Vision / HDR10+ pattern files"
for f in dovi_tool hdr10plus_tool mkvtoolnix; do brew list "$f" >/dev/null 2>&1 || brew install "$f" || echo "   (skipped $f – optional)"; done

PY=$(command -v python3.12 || command -v python3.13 || command -v python3)
echo "==> Python venv with $PY"
"$PY" -m venv .venv
./.venv/bin/pip install --upgrade pip >/dev/null
./.venv/bin/pip install -e ".[mac]"

echo
echo "spotread: $(command -v spotread || echo 'NOT FOUND')"
spotread -? 2>&1 | grep -E "^ +[0-9]+ = " || echo "No meter listed yet – plug in the Calibrite Display Plus HL and run: spotread -?"
echo
echo "Done. Run:   ./.venv/bin/python -m nitpick"
echo "Simulator:   ./.venv/bin/python -m nitpick --simulate"
echo "Mac app:     scripts/build_app.sh   (creates dist/Nitpick.app)"
