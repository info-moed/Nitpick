"""Native Mac window for the Nitpick UI (AppKit + WKWebView, same process as the engine).

The wizard page is the same one the browser used; this file adds what a real app needs:
a Dock icon and menus (Edit menu = copy/paste in text fields), JavaScript prompt() panels,
report windows that can be printed to PDF, keeping the Mac and TV awake while measuring,
and a sound + Dock bounce whenever Nitpick needs you at the TV.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

import AppKit
import Foundation
import objc
import WebKit
from PyObjCTools import AppHelper

from . import APP_NAME, __version__

KEEP_AWAKE = Foundation.NSActivityUserInitiated | Foundation.NSActivityIdleDisplaySleepDisabled

SELFTEST_JS = """
const post = (u, b) => fetch(u, {method: 'POST', body: JSON.stringify(b)}).then(r => r.json());
const r = await fetch('/api/info');
const j = await r.json();
for (let i = 0; i < 50 && document.body.innerText.length < 200; i++)  // let the wizard render
  await new Promise(res => setTimeout(res, 100));
const out = {status: r.status, version: j.version, error: j.error, title: document.title,
             header: !!document.querySelector('header'), text: document.body.innerText.length};
if (j.simulate) {   // drive one real step through the bundled engine: session, baseline, report
  const tv = j.tvs.find(t => t.modes.includes('sdr_movie'));
  await post('/api/session', {tv_id: tv.id, mode: 'sdr_movie', accuracy: 'quick'});
  await post('/api/run', {step: 'baseline'});
  let job = {};
  for (let i = 0; i < 200 && job.state !== 'done' && job.state !== 'error'; i++) {
    await new Promise(res => setTimeout(res, 100));
    job = await fetch('/api/job').then(r => r.json());
  }
  out.baseline = job.state === 'done' ? 'done' : (job.error || job.state);
  out.report = (await fetch('/api/report').then(r => r.text())).length;
}
return out;
"""


def _item(title, action, key="", target=None, mods=None):
    it = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
    if target is not None:
        it.setTarget_(target)
    if mods is not None:
        it.setKeyEquivalentModifierMask_(mods)
    return it


def _submenu(bar, title, items):
    m = AppKit.NSMenu.alloc().initWithTitle_(title)
    for it in items:
        m.addItem_(it)
    top = AppKit.NSMenuItem.alloc().init()
    top.setTitle_(title)
    top.setSubmenu_(m)
    bar.addItem_(top)
    return m


# WK delegate protocols aren't declared: PyObjC's protocol check rejects the block signatures below
class Desktop(AppKit.NSObject, protocols=[objc.protocolNamed("NSWindowDelegate")]):

    def initWithApp_selftest_(self, app, selftest):
        self = objc.super(Desktop, self).init()
        self.app = app
        self.selftest = selftest
        self.extra = []          # report windows (kept alive here)
        self.activity = None     # NSProcessInfo activity while measuring
        self.last_prompt = None
        self.last_job = None
        self.quit_confirmed = False
        return self

    # ------------------------------------------------------------------
    @objc.python_method
    def start(self):
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        rect = Foundation.NSMakeRect(0, 0, 1240, 860)
        self.web = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
        self.web.setUIDelegate_(self)
        self.web.setNavigationDelegate_(self)
        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable)
        self.win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, AppKit.NSBackingStoreBuffered, False)
        self.win.setTitle_(APP_NAME)
        self.win.setContentView_(self.web)
        self.win.setContentMinSize_((720, 520))
        self.win.setDelegate_(self)
        self.win.setReleasedWhenClosed_(False)
        self.win.center()
        self.win.setFrameAutosaveName_("NitpickMain")
        self._load()
        self._menus()
        if self.selftest:  # owner's rule: tests never show a window or take focus
            AppHelper.callLater(45, self._selftest_done, {"error": "timeout"})
            return
        AppKit.NSApp.setDelegate_(self)
        self.win.makeKeyAndOrderFront_(None)
        AppKit.NSApp.activateIgnoringOtherApps_(True)
        Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.5, self, "tick:", None, True)

    @objc.python_method
    def _load(self):
        self.web.loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(self.app.url)))

    @objc.python_method
    def _menus(self):
        bar = AppKit.NSMenu.alloc().init()
        cmd, shift, opt = (AppKit.NSEventModifierFlagCommand, AppKit.NSEventModifierFlagShift,
                           AppKit.NSEventModifierFlagOption)
        _submenu(bar, APP_NAME, [
            _item(f"About {APP_NAME}", "orderFrontStandardAboutPanel:"),
            AppKit.NSMenuItem.separatorItem(),
            _item(f"Hide {APP_NAME}", "hide:", "h"),
            _item("Hide Others", "hideOtherApplications:", "h", mods=cmd | opt),
            _item("Show All", "unhideAllApplications:"),
            AppKit.NSMenuItem.separatorItem(),
            _item(f"Quit {APP_NAME}", "terminate:", "q"),
        ])
        self.demo_item = _item("Demo Mode (Virtual TV, No Meter)", "toggleDemo:", target=self)
        self.demo_item.setState_(AppKit.NSControlStateValueOn if self.app.simulate else AppKit.NSControlStateValueOff)
        _submenu(bar, "File", [
            _item("Stop Measuring", "stopMeasuring:", ".", target=self),
            AppKit.NSMenuItem.separatorItem(),
            _item("Save Session", "saveSession:", "s", target=self),
            _item("Save Report", "saveReport:", "s", target=self, mods=cmd | shift),
            _item("Open Sessions Folder", "openSessions:", target=self),
            AppKit.NSMenuItem.separatorItem(),
            self.demo_item,
            AppKit.NSMenuItem.separatorItem(),
            _item("Print…", "printPage:", "p", target=self),
            _item("Close Window", "performClose:", "w"),
        ])
        _submenu(bar, "Edit", [
            _item("Undo", "undo:", "z"), _item("Redo", "redo:", "z", mods=cmd | shift),
            AppKit.NSMenuItem.separatorItem(),
            _item("Cut", "cut:", "x"), _item("Copy", "copy:", "c"), _item("Paste", "paste:", "v"),
            _item("Select All", "selectAll:", "a"),
        ])
        wm = _submenu(bar, "Window", [
            _item("Minimize", "performMiniaturize:", "m"), _item("Zoom", "performZoom:"),
        ])
        from . import log as logmod
        self.verbose_item = _item("Verbose Logging", "toggleVerbose:", target=self)
        self.verbose_item.setState_(AppKit.NSControlStateValueOn if logmod.verbose() else AppKit.NSControlStateValueOff)
        hm = _submenu(bar, "Help", [_item("Save Diagnostics…", "saveDiagnostics:", target=self),
                                    _item("Show Log", "showLog:", target=self), self.verbose_item])
        AppKit.NSApp.setMainMenu_(bar)
        AppKit.NSApp.setWindowsMenu_(wm)
        AppKit.NSApp.setHelpMenu_(hm)

    # -- menu actions ----------------------------------------------------
    @objc.python_method
    def _js(self, code):
        self.web.evaluateJavaScript_completionHandler_(code, None)

    def stopMeasuring_(self, sender):
        self.app.stop_job()

    def saveSession_(self, sender):
        if self.app.session:
            self._js("saveSess()")

    def saveReport_(self, sender):
        if self.app.session:
            self._js("saveRep()")

    def openSessions_(self, sender):
        from .server import sessions_dir
        AppKit.NSWorkspace.sharedWorkspace().openURL_(Foundation.NSURL.fileURLWithPath_(str(sessions_dir())))

    def saveDiagnostics_(self, sender):
        path = self.app.diagnostics()  # then show it in Finder, ready to attach
        AppKit.NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_([Foundation.NSURL.fileURLWithPath_(str(path))])

    def toggleVerbose_(self, sender):
        from . import log as logmod
        logmod.set_verbose(not logmod.verbose())
        sender.setState_(AppKit.NSControlStateValueOn if logmod.verbose() else AppKit.NSControlStateValueOff)

    def showLog_(self, sender):
        log = os.path.expanduser(f"~/Library/Logs/{APP_NAME}.log")
        if os.path.exists(log):
            AppKit.NSWorkspace.sharedWorkspace().openURL_(Foundation.NSURL.fileURLWithPath_(log))

    def toggleDemo_(self, sender):
        if self.app.job.get("state") == "running":
            return AppKit.NSBeep()
        if self.app.session and not self._ask("Switch mode and end the current session?",
                                              "Unsaved measurements in this session will be lost."):
            return
        self._end_session()
        self.app.simulate = not self.app.simulate
        sender.setState_(AppKit.NSControlStateValueOn if self.app.simulate else AppKit.NSControlStateValueOff)
        self._load()

    def printPage_(self, sender):
        key = AppKit.NSApp.keyWindow()
        view = key.contentView() if key else self.web
        if not isinstance(view, WebKit.WKWebView):
            view = self.web
        info = AppKit.NSPrintInfo.sharedPrintInfo().copy()
        info.setHorizontalPagination_(AppKit.NSPrintingPaginationModeFit)
        op = view.printOperationWithPrintInfo_(info)
        op.view().setFrame_(view.bounds())
        op.runOperationModalForWindow_delegate_didRunSelector_contextInfo_(key or self.win, None, None, None)

    @objc.python_method
    def _ask(self, msg, detail) -> bool:
        a = AppKit.NSAlert.alloc().init()
        a.setMessageText_(msg)
        a.setInformativeText_(detail)
        a.addButtonWithTitle_("Continue")
        a.addButtonWithTitle_("Cancel")
        return a.runModal() == AppKit.NSAlertFirstButtonReturn

    @objc.python_method
    def _end_session(self):
        app = self.app
        if app.session:
            app.session.stop_flag.set()   # quitting: end a running step too, then the same as Home
        app.job = {"state": "idle"}
        app.end_session()

    # -- app / window lifecycle -------------------------------------------
    def windowShouldClose_(self, sender):
        # ask here, not only in applicationShouldTerminate_: cancelling there would leave no window
        if sender is self.win and self.app.job.get("state") == "running":
            if not self._ask("A measurement is running. Quit anyway?",
                             "The current step will stop; finished steps are autosaved."):
                return False
            self.quit_confirmed = True
        return True

    def windowWillClose_(self, note):
        if note.object() is self.win:
            AppKit.NSApp.terminate_(None)

    def applicationShouldTerminate_(self, sender):
        if self.app.job.get("state") == "running" and not self.quit_confirmed and not self._ask(
                "A measurement is running. Quit anyway?", "The current step will stop; finished steps are autosaved."):
            return AppKit.NSTerminateCancel
        return AppKit.NSTerminateNow

    def applicationWillTerminate_(self, note):
        self._end_session()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, sender, visible):
        self.win.makeKeyAndOrderFront_(None)
        return True

    # -- every 0.5 s: keep awake while measuring, call the user when needed --
    def tick_(self, timer):
        app = self.app
        state = app.job.get("state")
        busy = state == "running" or app.live
        pi = Foundation.NSProcessInfo.processInfo()
        if busy and self.activity is None:
            self.activity = pi.beginActivityWithOptions_reason_(KEEP_AWAKE, "Measuring the TV")
        elif not busy and self.activity is not None:
            pi.endActivity_(self.activity)
            self.activity = None

        prompt = app.prompt.get("message") if app.prompt else None
        kind = app.prompt.get("kind") if app.prompt else None
        job = (state, app.job.get("t0"))
        if prompt and prompt != self.last_prompt:
            self._call_user("Submarine" if kind == "hdr" else "Glass")   # HDR has its own sound
        elif not prompt and getattr(self, "last_kind", None) == "hdr":
            self._call_user("Hero", attention=False)   # HDR switched as asked: carrying on
        elif (self.last_job and self.last_job[0] == "running" and state in ("done", "error")
              and job[1] == self.last_job[1] and app.job.get("t0") and Foundation.NSDate.date().timeIntervalSince1970() - app.job["t0"] > 15):
            self._call_user()   # a long step just finished
        self.last_prompt, self.last_job, self.last_kind = prompt, job, kind
        AppKit.NSApp.dockTile().setBadgeLabel_("!" if prompt else "")

    @objc.python_method
    def _call_user(self, sound: str = "Glass", attention: bool = True):
        if self.selftest:  # tests make no sound
            return
        snd = AppKit.NSSound.soundNamed_(sound)
        if snd:
            snd.play()
        if attention:
            AppKit.NSApp.requestUserAttention_(AppKit.NSInformationalRequest)

    # -- WKUIDelegate ------------------------------------------------------
    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, wv, cfg, action, feats):
        url = action.request().URL()
        if url is None or url.host() != "127.0.0.1":
            if url is not None:
                AppKit.NSWorkspace.sharedWorkspace().openURL_(url)  # e.g. the HGiG game search
            return None
        # our own pages (report): new window sharing the session cookie; File › Print makes a PDF
        rect = Foundation.NSMakeRect(0, 0, 980, 860)
        view = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
        view.setUIDelegate_(self)
        w = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, self.win.styleMask(), AppKit.NSBackingStoreBuffered, False)
        w.setReleasedWhenClosed_(False)
        w.setTitle_(f"{APP_NAME} Report")
        w.setContentView_(view)
        w.cascadeTopLeftFromPoint_(self.win.frame().origin)
        w.makeKeyAndOrderFront_(None)
        self.extra = [x for x in self.extra if x.isVisible()] + [w]
        return view

    @objc.typedSelector(b"v@:@@@@@?<v@?@>")
    def webView_runJavaScriptTextInputPanelWithPrompt_defaultText_initiatedByFrame_completionHandler_(
            self, wv, prompt, default, frame, handler):
        a = AppKit.NSAlert.alloc().init()
        a.setMessageText_(prompt)
        a.addButtonWithTitle_("OK")
        a.addButtonWithTitle_("Cancel")
        field = AppKit.NSTextField.alloc().initWithFrame_(Foundation.NSMakeRect(0, 0, 260, 24))
        field.setStringValue_(default or "")
        a.setAccessoryView_(field)
        a.window().setInitialFirstResponder_(field)
        ok = a.runModal() == AppKit.NSAlertFirstButtonReturn
        handler(field.stringValue() if ok else None)

    @objc.typedSelector(b"v@:@@@@?<v@?Z>")
    def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(self, wv, message, frame, handler):
        a = AppKit.NSAlert.alloc().init()
        a.setMessageText_(message)
        a.addButtonWithTitle_("OK")
        a.addButtonWithTitle_("Cancel")
        handler(a.runModal() == AppKit.NSAlertFirstButtonReturn)

    # -- WKNavigationDelegate ------------------------------------------------
    @objc.typedSelector(b"v@:@@@?<v@?q>")  # block signature, so handler() can be called
    def webView_decidePolicyForNavigationAction_decisionHandler_(self, wv, action, handler):
        url = action.request().URL()
        if url is not None and url.scheme() in ("http", "https") and url.host() != "127.0.0.1":
            AppKit.NSWorkspace.sharedWorkspace().openURL_(url)  # outside links go to the browser
            handler(WebKit.WKNavigationActionPolicyCancel)
        else:
            handler(WebKit.WKNavigationActionPolicyAllow)

    def webView_didFinishNavigation_(self, wv, nav):
        if self.selftest and wv is self.web:
            self.web.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
                SELFTEST_JS, {}, None, WebKit.WKContentWorld.pageWorld(), self._selftest_checked)

    def webView_didFailProvisionalNavigation_withError_(self, wv, nav, err):
        if self.selftest:
            self._selftest_done({"error": str(err)})

    # -- self-test (off-screen) -----------------------------------------------
    @objc.python_method
    def _selftest_checked(self, result, err):
        res = dict(result) if result is not None else {"error": str(err)}
        res.update(self._selftest_native())
        # without the secret the local server must refuse (other web pages can't drive it)
        bare = f"http://127.0.0.1:{self.app.port}/api/info"
        try:
            urllib.request.urlopen(bare, timeout=5)
            res["tokenless"] = 200
        except urllib.error.HTTPError as e:
            res["tokenless"] = e.code
        self.web.takeSnapshotWithConfiguration_completionHandler_(None, lambda img, e: self._snap(img, res))

    @objc.python_method
    def _selftest_native(self) -> dict:
        """The parts a double-click runs that the page can't see: menus, keep-awake, bundle isolation."""
        import subprocess
        out = {}
        bad = []
        for top in AppKit.NSApp.mainMenu().itemArray():
            for it in top.submenu().itemArray():
                tgt = it.target()
                if tgt is self and not self.respondsToSelector_(it.action()):  # macOS adds its own Edit items
                    bad.append(it.title())
        out["menus_ok"] = not bad and AppKit.NSApp.mainMenu().numberOfItems() == 5
        if bad:
            out["menu_problem"] = bad
        saved = self.app.job
        self.app.job = {"state": "running", "t0": 0}
        self.tick_(None)
        held = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
        self.app.job = saved
        self.tick_(None)
        out["keep_awake_ok"] = "Measuring the TV" in held and self.activity is None
        try:  # LG network control's libraries must be inside the bundle too
            import bscpylgtv  # noqa: F401
            import sqlitedict  # noqa: F401
            import websockets  # noqa: F401
            from bscpylgtv import WebOsClient
            out["lg_ok"] = all(callable(getattr(WebOsClient, n, None)) for n in ("connect", "set_settings"))
        except Exception as e:  # noqa: BLE001
            out["lg_ok"] = False
            out["lg_error"] = str(e)
        if getattr(sys, "frozen", False):  # py2app: nothing may load from outside the bundle
            root = os.path.realpath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            leaks = sorted({os.path.realpath(f) for m in list(sys.modules.values())
                            if (f := getattr(m, "__file__", None)) and not os.path.realpath(f).startswith(root)})
            out["outside_bundle"] = leaks[:5]
        return out

    @objc.python_method
    def _snap(self, img, res):
        if img is not None:
            rep = AppKit.NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
            png = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
            res["snapshot"] = bool(png.writeToFile_atomically_(self.selftest, True))
        self._selftest_done(res)

    @objc.python_method
    def _selftest_done(self, res):
        ok = (res.get("status") == 200 and res.get("version") == __version__ and res.get("header")
              and (res.get("text") or 0) > 200 and res.get("tokenless") == 403 and res.get("snapshot")
              and res.get("menus_ok") and res.get("keep_awake_ok") and res.get("lg_ok") and not res.get("outside_bundle")
              and (not self.app.simulate or (res.get("baseline") == "done" and (res.get("report") or 0) > 2000)))
        res["ok"] = bool(ok)
        print("SELFTEST " + json.dumps(res), flush=True)
        os._exit(0 if ok else 1)
