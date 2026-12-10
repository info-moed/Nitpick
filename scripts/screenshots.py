"""Website screenshots of the real UI in Demo Mode (virtual TV), taken off-screen: no window, no focus.

    .venv/bin/python scripts/screenshots.py        → docs/images/*.png

Runs against a temporary home folder (so no personal paths or sessions show), with copies of the meter
corrections installed on this Mac so the panel-type screen shows what Nitpick applies.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
real_argyll = Path.home() / "Library/Application Support/ArgyllCMS"
home = Path(tempfile.mkdtemp())
if real_argyll.is_dir():
    shutil.copytree(real_argyll, home / "Library/Application Support/ArgyllCMS")
os.environ["HOME"] = str(home)  # before Nitpick is imported: sessions, corrections, connection file
sys.path.insert(0, str(ROOT))

import AppKit  # noqa: E402
import Foundation  # noqa: E402
import objc  # noqa: E402
import WebKit  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402

from nitpick.server import App, serve  # noqa: E402

WAIT = "const sleep = ms => new Promise(r => setTimeout(r, ms));"
UNTIL_IDLE = "for (let i = 0; i < 600 && RUNNING; i++) await sleep(100);"
SHOTS = [  # (file, JavaScript run in the page before the snapshot)
    ("welcome", f"{WAIT} for (let i = 0; i < 100 && !(typeof INFO !== 'undefined' && INFO); i++) await sleep(100);"
                "setLevel('guided'); STATE = null; OBI = 0; onboarding(); window.scrollTo(0, 0);"),
    ("panel-type", "OB.tv = 'lg_oled_2021_2026'; OB.year = 2026; OB.panel = 'woled_tandem'; OB.corr = ''; OB.tvName = 'Den room';"
                   "OBI = OB_STEPS.indexOf('tv'); onboarding(); window.scrollTo(0, 0);"),
    ("white-balance", f"{WAIT} OB.mode = 'sdr_movie'; OB.minutes = 20; OB.nits = null; await start();"
                      f"go('wb2'); await run(); {UNTIL_IDLE} window.scrollTo(0, 0);"),
    ("live-adjust", f"{WAIT} go('adjust'); await startLive(); await sleep(2500); window.scrollTo(0, 0);"),
    ("final-check", f"{WAIT} go('verify'); await run(); {UNTIL_IDLE} await sleep(300); window.scrollTo(0, 0);"),
    ("my-tvs", f"{WAIT} const d = document.getElementById('drawer'); d.style.transition = 'none'; await openDrawer('tvs');"
               "document.querySelector('#drawer details').open = true; await sleep(1200);"
               "return JSON.stringify(d.getBoundingClientRect());"),
]


def calibrate(app):
    """Play the person with the remote on the virtual TV, so the final check shows a finished calibration."""
    s = app.session
    app.stop_live()
    s.run_step("baseline")
    steps = [("wb2", None), ("eotf", None)] + [("wbmp", f"{p:g}") for p in s.wbmp_points()] + [("cms", c) for c in s.cms_colors()]
    for step, key in steps:
        for _ in range(6):
            res = s.run_step(step, key)
            moves = (res.get("suggestion") or {}).get("moves") or []
            if res.get("passed") or not moves:
                break
            s.apply(step, moves, key)
            app.sim_apply({m["cid"]: m["to"] for m in moves})


class Shooter(AppKit.NSObject):
    def webView_didFinishNavigation_(self, wv, nav):
        if not getattr(self, "started", False):
            self.started = True
            self.next_shot()

    @objc.python_method
    def next_shot(self):
        if not self.queue:
            print(f"Saved {len(SHOTS)} screenshots to {OUT}", flush=True)
            os._exit(0)
        self.name, js = self.queue.pop(0)
        if self.name == "final-check":
            calibrate(self.app)
        self.web.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            js, {}, None, WebKit.WKContentWorld.pageWorld(), self.ran)

    @objc.python_method
    def ran(self, result, err):
        if err is not None:
            print(f"{self.name}: {err}", flush=True)
            os._exit(1)
        AppHelper.callLater(0.6, self.snap)  # let the page paint

    @objc.python_method
    def snap(self):
        cfg = WebKit.WKSnapshotConfiguration.alloc().init()
        cfg.setSnapshotWidth_(1280)  # 1x pixels: sharp enough for the site, small files
        self.web.takeSnapshotWithConfiguration_completionHandler_(cfg, self.save)

    @objc.python_method
    def save(self, img, err):
        rep = AppKit.NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
        rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(
            str(OUT / f"{self.name}.png"), True)
        self.next_shot()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    nsapp = AppKit.NSApplication.sharedApplication()
    nsapp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)
    nsapp.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
    app = App(simulate=True)
    serve(app, 0, open_browser=False, token="screenshots")
    cfg = WebKit.WKWebViewConfiguration.alloc().init()
    cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
    rect = Foundation.NSMakeRect(0, 0, 1280, 860)
    web = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
    win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(rect, 0, AppKit.NSBackingStoreBuffered, False)
    win.setContentView_(web)
    shooter = Shooter.alloc().init()
    shooter.web, shooter.queue, shooter.app = web, list(SHOTS), app
    web.setNavigationDelegate_(shooter)
    web.loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(app.url)))
    AppHelper.callLater(180, lambda: (print("timed out", flush=True), os._exit(1)))
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main()
