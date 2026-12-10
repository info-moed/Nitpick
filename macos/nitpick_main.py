"""py2app entry point for Nitpick.app (logs go to ~/Library/Logs/Nitpick.log)."""
import os
import sys

if "--selftest" not in sys.argv and not sys.stderr.isatty():
    path = os.path.expanduser("~/Library/Logs/Nitpick.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)   # a brand-new account may not have it yet
    if os.path.exists(path) and os.path.getsize(path) > 20_000_000:   # verbose logs add up: keep one old file
        os.replace(path, path + ".old")
    log = open(path, "a", buffering=1, encoding="utf-8")
    sys.stderr = log
    if "--mcp" not in sys.argv:  # with --mcp, stdout is the MCP channel
        sys.stdout = log

from nitpick.app import main

main()
