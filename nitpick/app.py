"""Entry point.  python -m nitpick [--simulate] [--port 8765] [--browser | --no-browser] [--selftest out.png] [--mcp]"""
from __future__ import annotations

import argparse
import os
import secrets
import signal
import sys
import time


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nitpick", description="Guided TV calibration (ArgyllCMS meter, macOS pattern window)")
    ap.add_argument("--simulate", action="store_true", help="virtual TV + simulated meter (no hardware)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--browser", action="store_true", help="use your web browser instead of the Nitpick window")
    ap.add_argument("--no-browser", action="store_true", help="server only; prints the link")
    ap.add_argument("--selftest", metavar="PNG", help="load the UI off-screen, check it, save a snapshot, exit")
    ap.add_argument("--mcp", action="store_true", help="MCP server on stdin/stdout that drives the open Nitpick app")
    a, _ = ap.parse_known_args(argv)  # Finder may pass -psn_… arguments
    if a.mcp:  # no window, no Dock icon: just the bridge an assistant launches
        from .mcp import serve_stdio
        return serve_stdio()

    # Finder launches apps with a bare PATH; spotread, ffmpeg, dovi_tool… live in Homebrew
    os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "/usr/bin:/bin")

    from . import __version__
    from . import log as logmod
    from .mcp import write_connection
    from .server import App, serve
    logmod.setup()
    import platform
    logmod.log.info("Nitpick %s starting (macOS %s, %s)%s", __version__, platform.mac_ver()[0], platform.machine(),
                    ", demo mode" if a.simulate else "")

    mac = sys.platform == "darwin"
    if mac:
        try:
            import AppKit
            from PyObjCTools import AppHelper
            from .patterns import macos as mp
        except ImportError as e:
            print(f"PyObjC missing ({e}); run scripts/setup_macos.sh. Falling back to browser/USB patterns.", file=sys.stderr)
            mac = False

    desktop = mac and not a.browser and not a.no_browser
    token = secrets.token_urlsafe(16)
    if mac:
        nsapp = AppKit.NSApplication.sharedApplication()
        nsapp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular if desktop and not a.selftest
                                   else AppKit.NSApplicationActivationPolicyAccessory)
        windows = {}

        def factory(display_id):
            w = windows.get(display_id)
            if w is None:
                w = windows[display_id] = mp.MacPatternWindow(display_id)
            return w

        app = App(simulate=a.simulate, mac_patterns=factory, list_displays=mp.list_displays, set_hdr=mp.set_hdr)
        serve(app, a.port, open_browser=not desktop and not a.no_browser, token=token)
        if a.no_browser and sys.stdout.isatty():  # to the Terminal only: the link holds the launch secret, so it stays out of the log
            print(f"Nitpick running at {app.url}", flush=True)
        if not a.selftest:
            write_connection(app.port, token)  # where `--mcp` finds this app
        if desktop:
            from .desktop import Desktop
            Desktop.alloc().initWithApp_selftest_(app, a.selftest).start()
        signal.signal(signal.SIGINT, lambda *x: AppHelper.stopEventLoop())
        AppHelper.runEventLoop(installInterrupt=True)
    else:
        app = App(simulate=a.simulate)
        serve(app, a.port, open_browser=not a.no_browser, token=token)
        if a.no_browser and sys.stdout.isatty():  # to the Terminal only: the link holds the launch secret, so it stays out of the log
            print(f"Nitpick running at {app.url}", flush=True)
        write_connection(app.port, token)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
