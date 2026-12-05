"""py2app entry point for Nitpick.app (logs go to ~/Library/Logs/Nitpick.log)."""
import os
import sys

if "--selftest" not in sys.argv and not sys.stderr.isatty():
    log = open(os.path.expanduser("~/Library/Logs/Nitpick.log"), "a", buffering=1, encoding="utf-8")
    sys.stderr = log
    if "--mcp" not in sys.argv:  # with --mcp, stdout is the MCP channel
        sys.stdout = log

from nitpick.app import main

main()
