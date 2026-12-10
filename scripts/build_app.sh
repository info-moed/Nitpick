#!/bin/bash
# Build a self-contained dist/Nitpick.app (Python, numpy, PyObjC and the UI inside the bundle),
# then run its off-screen self-test. Needs scripts/setup_macos.sh once (creates .venv).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || { echo "Run scripts/setup_macos.sh first" >&2; exit 1; }
"$PY" -m pip install -q "py2app>=0.28" "pyobjc-framework-WebKit>=10" "bscpylgtv==0.5.5"

echo "==> Icon"
"$PY" macos/make_icon.py build >/dev/null
echo "==> Bundle"
rm -rf dist/Nitpick.app build/py2app
(cd macos && "$PY" setup.py -q py2app >/dev/null)
APP="dist/Nitpick.app"

# Ad-hoc signature so Gatekeeper treats it as one consistent bundle
codesign --force --deep -s - "$APP" 2>/dev/null || true

codesign --verify --deep --strict "$APP"

echo "==> Self-test (off-screen, a copy outside the project, bare environment)"
TMP="$(mktemp -d)"
cp -R "$APP" "$TMP/"
(cd / && env -i HOME="$HOME" PATH=/usr/bin:/bin DYLD_PRINT_LIBRARIES=1 "$TMP/Nitpick.app/Contents/MacOS/Nitpick" \
    --simulate --selftest "$TMP/selftest.png" 2>"$TMP/dyld.log")
# the bundle must not reach back into the project or an installed Python
if grep -E "$ROOT|/Library/Frameworks/Python.framework|/opt/homebrew" "$TMP/dyld.log"; then
  echo "Bundle loads libraries from outside itself" >&2; exit 1
fi
rm -rf "$TMP"
echo "Built $APP ($(du -sh "$APP" | cut -f1)). Drag it to /Applications."
echo "First launch: right-click → Open. Log: ~/Library/Logs/Nitpick.log"
