"""macOS full-screen pattern window on a chosen display (PyObjC: AppKit, QuartzCore, Metal).

SDR: patches are CALayer background colors created in the *display's own* color space,
so ColorSync performs an identity conversion – the code values you ask for are what
the GPU sends (subject to the display's video LUT; see gamma_table_is_linear()).

HDR (experimental): a CAMetalLayer with wantsExtendedDynamicRangeContent, RGBA16Float and
the ITU-R BT.2100 PQ color space, cleared to PQ-encoded values. macOS must have HDR enabled
for the TV (System Settings → Displays → High Dynamic Range). macOS may still tone-map;
the wizard's HDR signal-path check measures this and recommends USB pattern files if so.

All AppKit work happens on the main thread; show() may be called from any thread.
"""
from __future__ import annotations

import threading
import time

import objc  # noqa: F401  (ensures PyObjC is present)
import AppKit
import Quartz
from PyObjCTools import AppHelper

try:
    import Metal
except ImportError:  # pragma: no cover
    Metal = None

from . import PatternOutput


# ---------------------------------------------------------------------------
# Display discovery & checks
# ---------------------------------------------------------------------------
_displays_lock = threading.Lock()  # PyObjC's lazy Quartz lookup races when two requests hit it at once


def set_hdr(display_id: int, on: bool) -> bool:
    """Turn the HDR switch in System Settings › Displays on or off for one screen. macOS has no public call for
    it, so this uses the one the system itself uses (SkyLight). Returns whether the screen is now as asked."""
    import ctypes
    try:
        sl = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight")
        sl.SLSDisplaySupportsHDRMode.restype = sl.SLSDisplayIsHDRModeEnabled.restype = ctypes.c_bool
        sl.SLSDisplaySupportsHDRMode.argtypes = sl.SLSDisplayIsHDRModeEnabled.argtypes = [ctypes.c_uint32]
        sl.SLSDisplaySetHDRModeEnabled.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_int, ctypes.c_int]
        if not sl.SLSDisplaySupportsHDRMode(display_id):
            return False
        if sl.SLSDisplayIsHDRModeEnabled(display_id) != on:
            sl.SLSDisplaySetHDRModeEnabled(display_id, on, 0, 0)
        for _ in range(20):   # the screen re-syncs: a few seconds
            if sl.SLSDisplayIsHDRModeEnabled(display_id) == on:
                time.sleep(3)   # and the TV switches its picture mode
                return True
            time.sleep(0.5)
    except (OSError, AttributeError):
        pass
    return False


def list_displays() -> list[dict]:
    with _displays_lock:
        return _list_displays()


def _list_displays() -> list[dict]:
    out = []
    for i, scr in enumerate(AppKit.NSScreen.screens()):
        desc = scr.deviceDescription()
        did = int(desc["NSScreenNumber"])
        f = scr.frame()
        try:
            name = scr.localizedName()
        except AttributeError:
            name = f"Display {i + 1}"
        try:
            edr_potential = float(scr.maximumPotentialExtendedDynamicRangeColorComponentValue())
        except AttributeError:
            edr_potential = 1.0
        out.append({
            "index": i, "id": did, "name": str(name),
            "builtin": bool(Quartz.CGDisplayIsBuiltin(did)),
            "main": bool(Quartz.CGDisplayIsMain(did)),
            "width": int(f.size.width), "height": int(f.size.height),
            "pixels_wide": int(Quartz.CGDisplayPixelsWide(did)), "pixels_high": int(Quartz.CGDisplayPixelsHigh(did)),
            "vendor": int(Quartz.CGDisplayVendorNumber(did)), "model": int(Quartz.CGDisplayModelNumber(did)),
            "edr_potential": edr_potential,
            "hdr_enabled": edr_potential > 1.0,
            "gamma_table_linear": gamma_table_is_linear(did),
        })
    return out


def guess_tv(displays: list[dict]) -> dict | None:
    ext = [d for d in displays if not d["builtin"]]
    return ext[0] if ext else None


def gamma_table_is_linear(display_id: int, tol: float = 0.004) -> bool | None:
    """True if the GPU video LUT is identity. A calibration curve (vcgt) in the TV's ColorSync
    profile would silently alter every patch. Returns None if the table can't be read."""
    try:
        res = Quartz.CGGetDisplayTransferByTable(display_id, 256, None, None, None, None)
        err, r, g, b, n = res
        if err != 0 or not n:
            return None
        for i in range(n):
            ideal = i / (n - 1)
            if max(abs(r[i] - ideal), abs(g[i] - ideal), abs(b[i] - ideal)) > tol:
                return False
        return True
    except Exception:
        return None


def _screen_for(display_id: int):
    for scr in AppKit.NSScreen.screens():
        if int(scr.deviceDescription()["NSScreenNumber"]) == int(display_id):
            return scr
    return None


def _on_main(fn, *args):
    """Run fn on the AppKit main thread and wait for it."""
    if AppKit.NSThread.isMainThread():
        return fn(*args)
    done = threading.Event()
    box = {}

    def run():
        try:
            box["v"] = fn(*args)
        except Exception as e:  # pragma: no cover
            box["e"] = e
        finally:
            done.set()

    AppHelper.callAfter(run)
    done.wait(10)
    if "e" in box:
        raise box["e"]
    return box.get("v")


# ---------------------------------------------------------------------------
# Pattern window
# ---------------------------------------------------------------------------
class MacPatternWindow(PatternOutput):
    name = "macOS window"

    def __init__(self, display_id: int):
        self.display_id = int(display_id)
        self.window = None
        self.root = None
        self.bg_layer = None
        self.patch_layer = None
        self.metal = None
        self.hdr_mode = None
        self.current = None
        _on_main(self._create)

    # -- creation ---------------------------------------------------------
    def _create(self):
        scr = _screen_for(self.display_id)
        if scr is None:
            raise RuntimeError(f"Display {self.display_id} not found – is the TV connected and not mirrored?")
        frame = scr.frame()
        w = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_screen_(
            frame, AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False, scr)
        w.setLevel_(AppKit.NSScreenSaverWindowLevel)
        w.setOpaque_(True)
        w.setBackgroundColor_(AppKit.NSColor.blackColor())
        w.setHidesOnDeactivate_(False)
        w.setIgnoresMouseEvents_(True)
        w.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary)
        try:
            w.setColorSpace_(scr.colorSpace())  # tag the window with the display's own space
        except Exception:
            pass
        w.setFrame_display_(frame, True)
        view = w.contentView()
        view.setWantsLayer_(True)
        self.root = view.layer()
        self.screen = scr
        self.window = w
        w.orderFrontRegardless()
        self._build_layers(hdr=False)

    def _build_layers(self, hdr: bool):
        for lyr in (self.bg_layer, self.patch_layer):
            if lyr is not None:
                lyr.removeFromSuperlayer()
        bounds = self.root.bounds()
        if hdr:
            if Metal is None:
                raise RuntimeError("pyobjc-framework-Metal is required for HDR patterns")
            if self.metal is None:
                dev = Metal.MTLCreateSystemDefaultDevice()
                self.metal = (dev, dev.newCommandQueue())
            pq = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceITUR_2100_PQ)

            def mk():
                lyr = Quartz.CAMetalLayer.layer()
                lyr.setDevice_(self.metal[0])
                lyr.setPixelFormat_(Metal.MTLPixelFormatRGBA16Float)
                lyr.setWantsExtendedDynamicRangeContent_(True)
                lyr.setColorspace_(pq)
                lyr.setFramebufferOnly_(True)
                try:
                    lyr.setContentsScale_(self.screen.backingScaleFactor())
                except Exception:
                    pass
                return lyr
            self.bg_layer, self.patch_layer = mk(), mk()
        else:
            self.bg_layer, self.patch_layer = Quartz.CALayer.layer(), Quartz.CALayer.layer()
        self.bg_layer.setFrame_(bounds)
        self.root.addSublayer_(self.bg_layer)
        self.root.addSublayer_(self.patch_layer)
        self.hdr_mode = hdr

    # -- drawing ----------------------------------------------------------
    def _cg_color(self, rgb):
        cs = self.screen.colorSpace().CGColorSpace()
        return Quartz.CGColorCreate(cs, (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0))

    def _clear_metal(self, layer, rgb):
        bounds = layer.bounds()
        scale = layer.contentsScale()
        layer.setDrawableSize_((max(1, bounds.size.width * scale), max(1, bounds.size.height * scale)))
        drawable = layer.nextDrawable()
        if drawable is None:
            return
        rpd = Metal.MTLRenderPassDescriptor.renderPassDescriptor()
        att = rpd.colorAttachments().objectAtIndexedSubscript_(0)
        att.setTexture_(drawable.texture())
        att.setLoadAction_(Metal.MTLLoadActionClear)
        att.setStoreAction_(Metal.MTLStoreActionStore)
        att.setClearColor_(Metal.MTLClearColorMake(float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0))
        cb = self.metal[1].commandBuffer()
        enc = cb.renderCommandEncoderWithDescriptor_(rpd)
        enc.endEncoding()
        cb.presentDrawable_(drawable)
        cb.commit()

    def _show_main(self, rgb, window_pct, background, hdr, pos):
        if self.hdr_mode != hdr:
            self._build_layers(hdr)
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        b = self.root.bounds()
        W, H = b.size.width, b.size.height
        if window_pct >= 100:
            fw, fh = W, H
        else:
            area = window_pct / 100.0
            fw, fh = W * area ** 0.5, H * area ** 0.5
        cx, cy = pos[0] * W, (1 - pos[1]) * H
        self.patch_layer.setFrame_(((cx - fw / 2, cy - fh / 2), (fw, fh)))
        bg = (background, background, background)
        if hdr:
            Quartz.CATransaction.commit()
            self._clear_metal(self.bg_layer, bg)
            self._clear_metal(self.patch_layer, rgb)
        else:
            self.bg_layer.setBackgroundColor_(self._cg_color(bg))
            self.patch_layer.setBackgroundColor_(self._cg_color(rgb))
            Quartz.CATransaction.commit()

    def show(self, rgb, window_pct=18, background=0.0, hdr=False, label="", patch=None, pos=(0.5, 0.5)):
        self.current = {"rgb": list(rgb), "window": window_pct, "label": label, "hdr": hdr, "pos": list(pos)}
        _on_main(self._show_main, tuple(rgb), float(window_pct), float(background), bool(hdr), tuple(pos))

    def close(self):
        if self.window is not None:
            _on_main(self.window.orderOut_, None)
