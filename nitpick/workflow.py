"""Calibration session: steps, measurement policy, suggestions, apply/re-test, verification.

Typical loop for every adjustable step (mirrors DisplayCAL's interactive adjustment,
extended to every control family):

    analysis = session.run_step("wb2")          # measure + analyze + suggestion
    session.apply("wb2", analysis["suggestion"]["moves"])   # you change the TV, then...
    analysis = session.run_step("wb2")          # re-test: predicted vs actual is recorded
"""
from __future__ import annotations

import collections
import json
import math
import os
import threading
import time
from dataclasses import asdict, dataclass, field

import numpy as np

from . import colormath as cm
from . import guidance as gd
from . import patches as pt
from .targets import MODE_LABELS, MODE_TARGET, TARGETS, Patch, Target, gray
from .log import log
from .meter import MeterError
from .tvdb import TVProfile, cms_style, wbmp_points

# ---------------------------------------------------------------------------
# Accuracy profiles (5 minutes → 8 hours)
# ---------------------------------------------------------------------------
ACCURACY = {
    "quick": dict(label="Quick", budget_min=5, steps=("baseline", "adjust", "wb2", "eotf", "verify"), gray_step=10, reads=1, settle=0.5, warmup_min=0,
                  wbmp_every=4, color_amps=(0.75,), verify="basic", drift_every=0, near_black=False),
    "standard": dict(label="Standard", budget_min=20, steps=("baseline", "adjust", "levels", "wb2", "eotf", "wbmp", "cms", "verify"), gray_step=10, reads=2, settle=0.8, warmup_min=0,
                     wbmp_every=2, color_amps=(0.75, 1.0), verify="standard", drift_every=0, near_black=True),
    "thorough": dict(label="Thorough", steps=("warmup", "baseline", "adjust", "levels", "wb2", "eotf", "wbmp", "cms", "verify"), budget_min=60, gray_step=5, reads=3, settle=1.0, warmup_min=15,
                     wbmp_every=1, color_amps=(0.5, 0.75, 1.0), verify="colorchecker", drift_every=12, near_black=True),
    "reference": dict(label="Reference", steps=("warmup", "baseline", "adjust", "levels", "wb2", "eotf", "wbmp", "cms", "verify"), budget_min=120, gray_step=2.5, reads=7, settle=2.0, warmup_min=30,
                      wbmp_every=1, color_amps=(0.25, 0.5, 0.75, 1.0), verify="extended", drift_every=10, near_black=True),
    "supreme": dict(label="Supreme", steps=("warmup", "baseline", "adjust", "levels", "wb2", "eotf", "wbmp", "cms", "verify"), budget_min=480, gray_step=2.5, reads=9, settle=2.0, warmup_min=45,
                    wbmp_every=1, color_amps=(0.25, 0.5, 0.75, 1.0), verify="cube", drift_every=8, near_black=True),
}

# Viewing-environment presets (SDR). Your explicit gamma / nits choices always win.
ROOMS = {
    "dark": {"label": "Dark room (< 5 lux)", "eotf": "bt1886", "gamma": 2.4, "suggest_nits": (100, 160),
             "note": "Reference viewing: BT.1886 and moderate white."},
    "dim": {"label": "Dim room (5–50 lux)", "eotf": "power", "gamma": 2.3, "suggest_nits": (150, 250),
            "note": "Slightly lighter gamma than reference."},
    "bright": {"label": "Bright room (> 50 lux)", "eotf": "power", "gamma": 2.2, "suggest_nits": (250, 600),
               "note": "Gamma 2.2 and a bright white so shadows survive ambient light. Do the black-level step "
                       "with lights off if you can: ambient light leaking under the meter inflates near-black readings."},
}


def no_light(label: str) -> MeterError:
    return MeterError(f"The meter read no light at all from {label}. Check that the test patch is showing on the TV "
                      "and that the meter sits over it, then run the step again.")


class Stopped(Exception):
    """The person pressed Stop: abandon the step, keep nothing half-measured."""


def room_from_lux(lux: float) -> str:
    return "dark" if lux < 5 else ("dim" if lux <= 50 else "bright")


STEPS = [
    ("setup", "Setup checklist & signal-path checks"),
    ("metercheck", "Check the meter"),
    ("warmup", "Panel warm-up"),
    ("baseline", "Baseline measurement (before)"),
    ("adjust", "Interactive adjustment: brightness & RGB (live)"),
    ("levels", "Black level & white clipping"),
    ("wb2", "2-point white balance"),
    ("eotf", "Gamma / EOTF"),
    ("wbmp", "Multipoint white balance"),
    ("cms", "Color management (primaries & secondaries)"),
    ("gaming", "HDR gaming: HGiG & console setup"),
    ("uniformity", "Panel uniformity (lottery check, move the meter)"),
    ("verify", "Final verification & report"),
]


@dataclass
class Settings:
    tv_id: str
    year: int | None
    mode: str
    accuracy: str = "standard"
    sdr_white_nits: float | None = None       # None = maximum (lock Brightness/Backlight at max)
    window_pct: int = 18                        # SDR default 18%, HDR 10%
    patch_x: float = 0.5                        # where the patch (and the meter) sits on the TV, 0–1 from the left
    patch_y: float = 0.5                        # … and from the top
    background: float = 0.0                     # window surround level (signal)
    wb2_low: float = 0.30
    wb2_high: float = 0.80
    anchor: str = "auto"                        # 'auto' | 'r' | 'g' | 'b' (channel held fixed in 2-pt)
    bits: int = 8
    cms_amp: float = 0.75
    multipoint_luminance: bool = True           # also fix gamma/EOTF per point with R=G=B moves
    eotf_override: str | None = None            # 'bt1886' | 'power' | 'pq'
    gamma_override: float | None = None
    room: str = "dim"                           # 'dark' | 'dim' | 'bright'
    ambient_lux: float | None = None
    panel: str | None = None                    # meter.PANELS id, e.g. 'woled_tandem'; None = the profile's


@dataclass
class Measured:
    pid: str
    label: str
    rgb: tuple
    XYZ: tuple
    n: int
    spread_pct: float
    t: float
    raw: list = field(default_factory=list)


class Session:
    def __init__(self, profile: TVProfile, settings: Settings, meter, pattern, log=print):
        self.profile = profile
        self.s = settings
        if settings.panel:  # e.g. a Samsung QD-OLED on the Samsung profile: OLED handling, QD-OLED panel class
            from .meter import panel_tech
            profile.data["display_tech"] = panel_tech(settings.panel, profile.data.get("display_tech"))
        self.meter = meter
        self.pattern = pattern
        self.log = log
        tkey = profile.mode(settings.mode).get("target") or MODE_TARGET.get(settings.mode, "sdr_movie")
        self.target: Target = Target.from_dict(TARGETS[tkey].to_dict())
        if settings.ambient_lux is not None:
            settings.room = room_from_lux(settings.ambient_lux)
        room = ROOMS.get(settings.room, ROOMS["dim"])
        if not self.target.hdr and tkey == "sdr_movie" and not settings.eotf_override:
            self.target.eotf, self.target.gamma = room["eotf"], room["gamma"]
        if settings.eotf_override:
            self.target.eotf = settings.eotf_override
        if settings.gamma_override:
            self.target.gamma = settings.gamma_override
        if self.target.hdr:
            self.s.bits = 10
            if settings.window_pct == 18:
                self.s.window_pct = 10
        self.acc = ACCURACY[settings.accuracy]
        self.controls = profile.controls_for_mode(settings.mode)
        self.values = {cid: int(c.default) for cid, c in self.controls.items()}
        self.priors = profile.priors()
        self.Lw: float | None = None   # measured white (SDR) at 100%
        self.Lb: float = 0.0           # measured black
        self.hdr_peak: float | None = None
        self.solvers: dict = {}
        self.saturated: dict = {}
        self.top_anchor: int | None = None  # channel found clipping at the top end       # multipoint pct -> channel that hit its limit
        self.pending: dict = {}         # (step,key) -> prediction for re-test comparison
        self.history: list = []
        self.results: dict = {}         # step -> last analysis
        self.snapshots: dict = {}       # 'baseline' / 'final' -> verification rows
        # the latest measurements and read times; live adjust reads for hours, so both are capped
        self.readings = collections.deque(maxlen=5000)   # averaged measurements, kept in the saved session
        self.read_times = collections.deque(maxlen=2000)   # seconds per raw read (for ETA)
        self.lock = threading.RLock()
        self._last_insert = time.time()
        self.stop_flag = threading.Event()
        self.last_read_t: float | None = None
        self.wait_user = lambda message: None   # UI hook: block until the user confirms (e.g. meter moved)
        self.ab_corrections: list = []          # [(label, path)] the meter check compares the chosen correction with
        self.uniformity: dict | None = None
        self.hgig_result: dict | None = None
        self.app: dict = {}                     # kept in the saved session: the TV's name, the meter correction

    # ------------------------------------------------------------------
    # Target helpers
    # ------------------------------------------------------------------
    @property
    def M(self):
        return self.target.M()

    @property
    def Minv(self):
        return np.linalg.inv(self.target.M())

    def white_ref(self) -> float:
        if self.target.hdr:
            return self.hdr_peak or 1000.0
        return self.Lw or 100.0

    def target_XYZ(self, rgb) -> np.ndarray:
        if self.target.hdr:
            return self.target.target_XYZ(rgb, self.white_ref(), self.Lb)
        return self.target.target_XYZ(rgb, self.Lw or 100.0, self.Lb)

    def target_Y(self, v: float) -> float:
        if self.target.hdr:
            return self.target.target_Y_gray(v, self.white_ref(), self.Lb)
        return self.target.target_Y_gray(v, self.Lw or 100.0, self.Lb)

    # ------------------------------------------------------------------
    # Measurement policy
    # ------------------------------------------------------------------
    def set_file_patterns(self, patches: list[Patch], manifest: dict | None = None):
        """USB/external file mode: only these patches exist; requests snap to the nearest one."""
        self.file_patches = {p.pid: p for p in patches}
        self.file_manifest = manifest or {}

    def _snap(self, p: Patch) -> Patch:
        fp = getattr(self, "file_patches", None)
        if not fp or p.pid in fp:
            return p
        cands = [q for q in fp.values() if q.kind == p.kind or (p.kind in ("gray", "black", "white") and q.kind in ("gray", "black", "white"))]
        same = [q for q in cands if q.pid.split("_")[0] == p.pid.split("_")[0]] or cands
        return min(same, key=lambda q: sum((a - b) ** 2 for a, b in zip(q.rgb, p.rgb)))

    def show(self, p: Patch, window: int | None = None, pos=None):
        pos = pos or (self.s.patch_x, self.s.patch_y)
        sig = self.target.signal_in_container(p.rgb)
        self.pattern.show(tuple(float(v) for v in sig), window or self.s.window_pct, self.s.background,
                          hdr=self.target.hdr, label=p.label, patch=p, pos=pos)

    def _oled_insertion(self):
        if not self.profile.is_oled:
            return
        if time.time() - self._last_insert > 45:
            self.pattern.show((0.25, 0.25, 0.25), 100, 0.0, hdr=self.target.hdr, label="OLED anti-dimming insert")
            time.sleep(5 if self.acc["settle"] >= 0.8 else 2)
            self._last_insert = time.time()

    def measure(self, p: Patch, reads: int | None = None, settle: float | None = None, window=None,
                pos=None, need_light: bool = True) -> Measured:
        reads = reads or self.acc["reads"]
        settle = self.acc["settle"] if settle is None else settle
        p = self._snap(p)
        if self.stop_flag.is_set():
            raise Stopped()
        with self.lock:
            self._oled_insertion()
            self.show(p, window, pos)
            if settle:
                time.sleep(settle)
            if self.stop_flag.is_set():  # e.g. released from a "play this USB file" wait by Stop
                raise Stopped()
            raw = []
            for _ in range(reads):
                t0 = time.time()
                for attempt in range(3):   # one misread must not throw away a sweep that took hours
                    try:
                        r = self.meter.read()
                        # black may read 0 on an OLED; a patch at half signal or more may not (it isn't showing)
                        if need_light and max(p.rgb) >= 0.5 and r.XYZ[1] <= 0:
                            raise no_light(p.label)
                        break
                    except MeterError as e:
                        if self.stop_flag.is_set():
                            raise Stopped() from None
                        if attempt == 2:
                            raise
                        log.warning("reading %s failed (%s); reading it again", p.pid, e)
                self.read_times.append((time.time() - t0, p.level))
                self.last_read_t = time.time()   # the window shows how long ago: waiting or hanging
                raw.append(np.array(r.XYZ, float))
            arr = np.array(raw)
            if len(arr) >= 5:  # trimmed mean on luminance
                order = np.argsort(arr[:, 1])
                k = max(1, len(arr) // 5)
                arr = arr[order[k:-k]]
            XYZ = arr.mean(axis=0)
            spread = float(np.std(np.array(raw)[:, 1]) / max(XYZ[1], 1e-9) * 100) if len(raw) > 1 else 0.0
            m = Measured(p.pid, p.label, tuple(p.rgb), tuple(float(v) for v in XYZ), len(raw), spread, time.time(),
                         [tuple(map(float, x)) for x in raw])
            log.debug("measured %s: XYZ %.4f %.4f %.4f (%d reads, spread %.2f%%)", p.pid, *m.XYZ, m.n, spread)
            self.readings.append(m)
            return m

    def measure_set(self, plist: list[Patch], drift_every: int = 0, progress=None) -> list[Measured]:
        out, refs = [], []
        ref_patch = gray(0.75 if not self.target.hdr else 0.58, self.s.bits)
        if drift_every:
            refs.append((0, np.array(self.measure(ref_patch).XYZ)))
        for i, p in enumerate(plist):
            out.append(self.measure(p))  # raises Stopped: a partial sweep must not become the baseline
            if progress:
                progress(i + 1, len(plist), p)
            if drift_every and (i + 1) % drift_every == 0:
                refs.append((i + 1, np.array(self.measure(ref_patch).XYZ)))
        if drift_every and len(refs) > 1:
            self._drift_correct(out, refs)
        return out

    @staticmethod
    def _drift_correct(out, refs):
        idx = np.array([r[0] for r in refs], float)
        ref0 = refs[0][1]
        ratios = np.array([ref0 / np.maximum(r[1], 1e-9) for r in refs])
        for i, m in enumerate(out):
            corr = np.array([np.interp(i + 0.5, idx, ratios[:, c]) for c in range(3)])
            m.raw.append(("drift_ratio", tuple(map(float, corr))))
            m.XYZ = tuple(float(v) for v in np.array(m.XYZ) * corr)

    # ------------------------------------------------------------------
    # Analysis of one measured patch
    # ------------------------------------------------------------------
    def analyze(self, m: Measured, kind: str = None) -> dict:
        XYZ = np.array(m.XYZ)
        T = self.target_XYZ(m.rgb)
        x, y = cm.XYZ_to_xy(XYZ)
        tx, ty = cm.XYZ_to_xy(T) if T[1] > 0 else (float("nan"), float("nan"))
        is_gray = abs(m.rgb[0] - m.rgb[1]) < 1e-9 and abs(m.rgb[1] - m.rgb[2]) < 1e-9
        row = {"pid": m.pid, "label": m.label, "rgb": m.rgb, "XYZ": list(XYZ), "x": x, "y": y, "Y": float(XYZ[1]),
               "target_x": tx, "target_y": ty, "target_Y": float(T[1]), "spread_pct": m.spread_pct, "n": m.n,
               "gray": is_gray}
        if XYZ[1] <= 0:
            return row
        row["lum_err_pct"] = (XYZ[1] / T[1] - 1) * 100 if T[1] > 1e-6 else float("nan")
        if self.target.hdr:
            row["dITP"] = cm.delta_itp(XYZ, T)
            ref_Y = max(T[1], 1e-3) if is_gray else self.target.target_Y_gray(max(m.rgb), self.white_ref(), self.Lb)
        else:
            ref_Y = self.Lw or max(XYZ[1], 1e-3)
        ref = self.target.white_XYZ(ref_Y)
        if is_gray:
            e = gd.gray_errors(XYZ, T, ref)
            row.update(de=e["de"], de_chroma=e["de_chroma"])
            row["balance"] = gd.balance_percent(XYZ, self.Minv)
            a = cm.analyze(XYZ)
            row.update(cct=a.cct, duv=a.duv)
            v = m.rgb[0]
            if not self.target.hdr and 0 < v < 1 and self.Lw:
                row["gamma"] = cm.point_gamma(v, XYZ[1], self.Lw)
                row["target_gamma"] = cm.point_gamma(v, T[1], self.Lw)
        else:
            row["de"] = cm.delta_e_2000(cm.XYZ_to_Lab(XYZ, ref), cm.XYZ_to_Lab(T, ref))
        return row

    @staticmethod
    def summarize(rows: list[dict]) -> dict:
        g = [r for r in rows if r.get("gray") and r["rgb"][0] >= 0.05 and "de" in r]
        c = [r for r in rows if not r.get("gray") and "de" in r]

        def stats(vals):
            vals = [v for v in vals if v is not None and math.isfinite(v)]
            return {"avg": float(np.mean(vals)) if vals else None, "max": float(np.max(vals)) if vals else None}

        out = {"gray_de": stats([r["de"] for r in g]), "gray_de_chroma": stats([r.get("de_chroma") for r in g]),
               "color_de": stats([r["de"] for r in c]), "n": len(rows)}
        gam = [r["gamma"] for r in g if r.get("gamma") and 0.1 <= r["rgb"][0] <= 0.9]
        if gam:
            out["avg_gamma"] = float(np.mean(gam))
        itp = [r["dITP"] for r in rows if "dITP" in r]
        if itp:
            out["dITP"] = stats(itp)
        return out

    # ------------------------------------------------------------------
    # Control helpers
    # ------------------------------------------------------------------
    def _u(self, cids):
        return np.array([self.values.get(c, 0) for c in cids], float)

    def _bounds_dict(self):
        return {cid: {"min": c.min, "max": c.max} for cid, c in self.controls.items()}

    def _moves(self, cids, du) -> list[dict]:
        out = []
        for cid, d in zip(cids, du):
            if int(d) == 0:
                continue
            c = self.controls[cid]
            cur = self.values.get(cid, 0)
            out.append({"cid": cid, "label": c.label, "path": c.path, "from": cur, "to": int(cur + d),
                        "delta": int(d), "text": f"{c.label} {'+' if d > 0 else ''}{int(d)}  ({cur} → {int(cur + d)})",
                        "confidence": c.confidence})
        return out

    def set_values(self, values: dict):
        """User reports current TV values (e.g. after applying or when starting from non-default)."""
        for cid, v in values.items():
            if cid in self.controls:
                self.values[cid] = int(v)

    def apply(self, step: str, moves: list[dict], key=None):
        """User applied the suggested moves on the TV."""
        with self.lock:
            for mv in moves:
                self.values[mv["cid"]] = int(mv["to"])
            res = self.results.get(self._rkey(step, key), {})
            self.pending[self._rkey(step, key)] = {
                "t": time.time(), "moves": moves, "before": res.get("metric"),
                "predicted": (res.get("suggestion") or {}).get("predicted")}

    @staticmethod
    def _rkey(step, key):
        return f"{step}:{key}" if key is not None else step

    def _finish(self, step: str, key, analysis: dict):
        """Attach re-test comparison if the user applied a suggestion for this step/key."""
        rk = self._rkey(step, key)
        if rk in self.pending:
            p = self.pending.pop(rk)
            entry = {"step": step, "key": key, "t": time.time(), "moves": p["moves"],
                     "before": p["before"], "predicted": p["predicted"], "actual": analysis.get("metric")}
            if entry["before"] is not None and entry["actual"] is not None:
                entry["improvement"] = entry["before"] - entry["actual"]
            self.history.append(entry)
            analysis["retest"] = entry
        self.results[rk] = analysis
        return analysis

    def _solver(self, key, factory):
        if key not in self.solvers:
            sv = self.solvers[key] = factory()
            saved = getattr(self, "_saved_solvers", {}).pop(repr(key), None)
            if saved and saved["cids"] == sv.cids:  # resumed session: keep what was learned about this TV
                sv.J, sv.updates = np.array(saved["J"], float), saved["updates"]
        return self.solvers[key]

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------
    def available_steps(self) -> list[dict]:
        c = self.controls
        out = []
        for sid, label in STEPS:
            ok = True
            if sid == "warmup" and self.acc["warmup_min"] == 0:
                ok = False
            recommended = sid in ("setup", "metercheck") or sid in self.acc["steps"]
            if sid == "wb2" and not any(k.startswith("wb2.") for k in c):
                ok = False
            if sid == "wbmp" and not any(k.startswith("wbmp.") for k in c):
                ok = False
            if sid == "cms" and not any(k.startswith("cms.") for k in c):
                ok = False
            if sid == "uniformity":
                recommended = self.s.accuracy in ("thorough", "reference", "supreme")
            if sid == "gaming":
                ok = self.s.mode in ("hdr10_game", "hdr10plus_game", "dv_game")
                recommended = ok
            if sid == "levels" and self.target.hdr:
                label = "HDR peak & clipping"
            out.append({"id": sid, "label": label, "available": ok, "recommended": ok and recommended})
        return out

    def setup_checklist(self) -> dict:
        return {"mode": MODE_LABELS.get(self.s.mode, self.s.mode),
                "picture_mode": self.profile.mode(self.s.mode).get("picture_mode"),
                "enter": self.profile.mode(self.s.mode).get("enter"),
                "pattern_source": self.profile.mode(self.s.mode).get("pattern_source", "mac"),
                "items": self.profile.setup_items(self.s.mode),
                "notes": self.profile.notes_for(self.s.mode),
                "menus": self.profile.data.get("menus", {}),
                "meter_correction": self.profile.data.get("meter_correction", "")}

    def room_info(self) -> dict:
        r = ROOMS.get(self.s.room, ROOMS["dim"])
        return {"room": self.s.room, **r, "ambient_lux": self.s.ambient_lux,
                "target_eotf": self.target.eotf, "target_gamma": self.target.gamma}

    # --- uniformity (panel lottery) -------------------------------------
    def run_uniformity(self, grid: int = 3, level: float | None = None) -> dict:
        """Measure the same gray window at grid positions; the user moves the meter each time."""
        level = level if level is not None else (0.5 if not self.target.hdr else float(cm.pq_inverse_eotf(100)))
        p = gray(level, self.s.bits)
        coords = [((i + 0.5) / grid, (j + 0.5) / grid) for j in range(grid) for i in range(grid)]
        window = max(4, int(100 / (grid * grid)))
        pts = []
        for k, (x, y) in enumerate(coords):
            self.show(p, window, (x, y))
            self.wait_user(f"Move the meter to position {k + 1} of {len(coords)} "
                           f"({'left' if x < 0.4 else 'right' if x > 0.6 else 'center'}, "
                           f"{'top' if y < 0.4 else 'bottom' if y > 0.6 else 'middle'}), then continue.")
            m = self.measure(p, window=window, pos=(x, y))
            pts.append({"pos": (x, y), "XYZ": m.XYZ})
        c = pts[len(pts) // 2]["XYZ"]
        ref = self.target.white_XYZ(c[1])
        out = []
        for q in pts:
            X = np.array(q["XYZ"])
            Xn = X * (c[1] / X[1])  # color only (luminance handled separately)
            de = cm.delta_e_2000(cm.XYZ_to_Lab(Xn, ref), cm.XYZ_to_Lab(np.array(c), ref))
            out.append({"pos": q["pos"], "Y": float(X[1]), "lum_dev_pct": float((X[1] / c[1] - 1) * 100), "de": de})
        self.uniformity = {"grid": grid, "level": level, "points": out,
                           "max_de": max(o["de"] for o in out),
                           "max_lum_dev_pct": max(abs(o["lum_dev_pct"]) for o in out)}
        return self._finish("uniformity", None, {**self.uniformity, "metric": self.uniformity["max_de"],
                                                 "passed": True, "suggestion": {"moves": []}})

    def hdr_signal_check(self) -> dict:
        """Mac HDR output sanity check: do PQ code values land where ST 2084 says (below the TV's roll-off)?"""
        if not self.target.hdr:
            return {"ok": True, "skipped": True}
        rows = []
        for nits in (50, 100, 203, 400):
            p = gray(float(cm.pq_inverse_eotf(nits)), self.s.bits)
            m = self.measure(p)
            rows.append({"signal_nits": nits, "measured": m.XYZ[1], "ratio": m.XYZ[1] / nits})
        ratios = [r["ratio"] for r in rows]
        if min(ratios) <= 0:
            raise no_light("the HDR test patches")
        spread = (max(ratios) / min(ratios) - 1) * 100
        level = sum(ratios) / len(ratios)
        ok = spread < 20 and 0.6 < level < 1.6
        msg = ("HDR signal path looks sane: PQ levels track within "
               f"{spread:.0f}% (overall {level*100:.0f}% of nominal)." if ok else
               "macOS appears to be altering the HDR signal (levels don't track ST 2084: "
               f"spread {spread:.0f}%, overall {level*100:.0f}% of nominal). Use USB pattern files for HDR.")
        return {"ok": ok, "rows": rows, "message": msg}

    def scores(self) -> dict:
        from .scoring import report_scores
        return report_scores(self)

    # --- meter check --------------------------------------------------
    def run_metercheck(self) -> dict:
        """Catch the setup mistakes that spoil a long run: meter not on the screen, readings that jump,
        light leaking under the meter. Five reads of white, one of black."""
        hdr, b = self.target.hdr, self.s.bits
        w = self.measure(gray(float(cm.pq_inverse_eotf(203)) if hdr else 1.0, b), reads=5,
                         settle=max(self.acc["settle"], 0.5), need_light=False)   # this step explains it itself
        k = self.measure(gray(0.0, b), reads=1)
        Y, Yb, spread = w.XYZ[1], max(k.XYZ[1], 0.0), w.spread_pct
        problems = []
        if Y < 5:
            problems.append(f"The meter barely sees any light ({Y:.1f} nits). Put it flat on the middle of the TV, "
                            "facing the screen, and check the test patch is showing under it.")
        else:
            if spread > 0.5:
                problems.append(f"Readings of the same white jump by {spread:.1f}% (should be under 0.5%). Tape the "
                                "cable so the meter can't move, and keep the room light steady.")
            if self.profile.is_oled and Yb > 0.05:
                problems.append(f"Black reads {Yb:.3f} nits on an OLED, which should be nearly 0: light is getting under "
                                "the meter. Press it flat against the screen and darken the room.")
            elif not self.profile.is_oled and Yb > Y / 300:
                problems.append(f"Black is only {Y / max(Yb, 1e-9):.0f}:1 below white: light may be leaking under the "
                                "meter, or the room is bright. (Normal if local dimming is off on this TV.)")
        ab = self._correction_ab(w) if not problems else None
        return self._finish("metercheck", None, {"rows": [self.analyze(w), self.analyze(k)], "problems": problems,
                                                 "passed": not problems, "metric": None, "white_nits": Y,
                                                 "black_nits": Yb, "spread_pct": spread, "correction_ab": ab,
                                                 "suggestion": {"moves": []}})

    def _correction_ab(self, w: Measured) -> list | None:
        """Read the same white through the alternative corrections: how much does the choice move this meter?"""
        alts = [a for a in self.ab_corrections]
        if not alts or not hasattr(self.meter, "read_with_corrections"):
            return None
        with self.lock:
            self.show(gray(float(cm.pq_inverse_eotf(203)) if self.target.hdr else 1.0, self.s.bits))
            time.sleep(max(self.acc["settle"], 0.5))
            readings = self.meter.read_with_corrections([p for _, p in alts])
        X0 = np.array(w.XYZ)
        x0, y0 = cm.XYZ_to_xy(X0)
        ref = self.target.white_XYZ(X0[1])
        out = []
        for (label, _), r in zip(alts, readings):
            X = np.array(r.XYZ)
            x, y = cm.XYZ_to_xy(X)
            de = cm.delta_e_2000(cm.XYZ_to_Lab(X * (X0[1] / max(X[1], 1e-9)), ref), cm.XYZ_to_Lab(X0, ref))
            out.append({"label": label, "x": x, "y": y, "dxy": float(math.hypot(x - x0, y - y0)), "de": de,
                        "dY_pct": float((X[1] / max(X0[1], 1e-9) - 1) * 100)})
        return out

    # --- warm-up ------------------------------------------------------
    WARM_STEADY = 6   # readings in a row (a minute) within 0.5 %: the panel is warm

    def run_warmup(self, minutes: float | None = None, interval_s: float = 10, progress=None) -> dict:
        """Until the panel is steady (a TV that has been on is warm after a minute), at most the profile's minutes.
        The measuring patch, not a full screen: an OLED dims a static full-screen gray by itself, which never
        reads as steady."""
        minutes = self.acc["warmup_min"] if minutes is None else minutes
        p = gray(0.5, self.s.bits)
        t_end = time.time() + minutes * 60
        series = []
        while time.time() < t_end and not self.stop_flag.is_set():
            m = self.measure(p, reads=1, settle=0.2)
            series.append((time.time(), m.XYZ[1]))
            if progress:
                progress(series)
            if len(series) >= self.WARM_STEADY:
                recent = [v for _, v in series[-self.WARM_STEADY:]]
                if (max(recent) - min(recent)) / max(np.mean(recent), 1e-6) < 0.005:
                    break
            self.stop_flag.wait(interval_s)  # Stop ends warm-up early (that's all stopping it means)
        stable = len(series) >= 2 and series[0][1] > 0 and abs(series[-1][1] / series[0][1] - 1) * 100
        return {"series": series, "drift_pct": stable, "done": True}

    # --- baseline / verify -------------------------------------------
    def verification_patches(self, which: str | None = None, acc: dict | None = None) -> list[Patch]:
        a = acc or self.acc  # estimates pass another profile instead of swapping self.acc under a running job
        which = which or a["verify"]
        b, t = self.s.bits, self.target
        g = pt.grayscale(t, 10 if which in ("basic", "standard") else a["gray_step"], b, extra_low=a["near_black"])
        cols = pt.colors(t, (0.75,) if which == "basic" else a["color_amps"], True, b)
        out = g + cols
        if which in ("colorchecker", "extended", "cube"):
            out += pt.colorchecker(t, b)
        if which in ("extended", "cube"):
            out += pt.saturation_sweep(t, bits=b)
        if which == "cube" and not getattr(self, "file_patches", None):
            out += pt.rgb_cube(9, b)
        seen, uniq = set(), []
        for p in out:
            if p.pid not in seen:
                seen.add(p.pid)
                uniq.append(p)
        return uniq

    def _measure_white_black(self):
        if self.target.hdr:
            m = self.measure(gray(1.0, self.s.bits))
            self.hdr_peak = m.XYZ[1]
            self.target.hdr_peak_nits = self.hdr_peak
        else:
            self.Lw = self.measure(gray(1.0, self.s.bits)).XYZ[1]
        self.Lb = max(self.measure(gray(0.0, self.s.bits)).XYZ[1], 0.0)

    def run_sweep(self, snapshot: str, which: str | None = None, progress=None) -> dict:
        self._measure_white_black()
        ms = self.measure_set(self.verification_patches(which), self.acc["drift_every"], progress)
        rows = [self.analyze(m) for m in ms]
        summ = self.summarize(rows)
        self.snapshots[snapshot] = {"rows": rows, "summary": summ, "Lw": self.Lw, "Lb": self.Lb,
                                    "hdr_peak": self.hdr_peak, "t": time.time(), "values": dict(self.values)}
        return self.snapshots[snapshot]

    # --- interactive adjustment (DisplayCAL-style) --------------------
    def adjust_read(self) -> dict:
        """One live reading of the white patch with bars, ΔE, CCT, luminance vs target, and moves.

        No learning here: readings keep arriving while the person is still pressing the remote, before
        they report the new values, so a change can't be paired with the values that caused it (learning
        from that drove the solver's effects to zero and flipped signs). Each suggestion starts from the
        current reading and the profile's per-click effects; the later steps learn this TV.
        """
        lvl = 1.0 if not self.target.hdr else float(cm.pq_inverse_eotf(min(self.hdr_peak or 1000, 1000) * 0.7))
        p = gray(lvl, self.s.bits)
        m = self.measure(p, reads=1, settle=0.0)
        XYZ = np.array(m.XYZ)
        tgt_white = self.target.white_XYZ(XYZ[1])
        lab_ref = tgt_white
        de = cm.delta_e_2000(cm.XYZ_to_Lab(XYZ, lab_ref), cm.XYZ_to_Lab(tgt_white, lab_ref))
        x, y = cm.XYZ_to_xy(XYZ)
        T, dloc = cm.locus_delta(x, y, daylight=True)
        out = {"Y": float(XYZ[1]), "x": x, "y": y, "cct": T, "duv": cm.duv(x, y), "de_white": de,
               "de_locus": dloc, "bars": gd.balance_percent(XYZ, self.Minv), "moves": []}
        tgt_nits = None if self.target.hdr else self.s.sdr_white_nits
        out["target_nits"] = tgt_nits
        if tgt_nits:
            out["lum_err_pct"] = (XYZ[1] / tgt_nits - 1) * 100
            if "backlight" in self.controls and abs(out["lum_err_pct"]) > self.target.gate_white_lum_pct:
                sv = self._solver(("adjust", "backlight"), lambda: gd.scalar_solver(
                    "backlight", self._bounds_dict(), self.priors["backlight_per_step"], "ln(Y/Yt)"))
                f = np.array([math.log(XYZ[1] / tgt_nits)])
                u = self._u(sv.cids)
                du, _ = sv.suggest(f, u)
                out["moves"] += self._moves(sv.cids, du)
        else:
            out["lum_note"] = "Max-brightness mode: keep Brightness/Backlight/OLED light at maximum."
        # RGB gains at the high point, anchored so the brightest result is kept
        anchor = self._anchor(XYZ)
        gains = [f"wb2.{c}_gain" for i, c in enumerate("rgb") if i != anchor and f"wb2.{c}_gain" in self.controls]
        if gains:
            def fac():
                J = np.zeros((2, len(gains)))
                others = [i for i in range(3) if i != anchor]
                for j, cid in enumerate(gains):
                    J[others.index("rgb".index(cid[4])), j] = self.priors["gain_high"]
                lo = np.array([self.controls[c].min for c in gains], float)
                hi = np.array([self.controls[c].max for c in gains], float)
                return gd.LinearSolver(gains, ["ln(o1/a)", "ln(o2/a)"], J, lo, hi)
            sv = self._solver(("adjust", "gains", anchor), fac)
            f = gd.balance_features(XYZ, self.Minv, anchor)
            u = self._u(sv.cids)
            # a color that is still short with its gain already at maximum can't rise further: hold it instead
            # and lower the others (the next reading uses it; same rule as the 2-point step's top_anchor)
            others = [i for i in range(3) if i != anchor]
            for c in gains:
                k = others.index("rgb".index(c[4]))
                if self.values.get(c, 0) >= self.controls[c].max and f[k] < -0.005 and f[k] <= min(f):
                    self.top_anchor = "rgb".index(c[4])
            if de > 0.5:
                du, fp = sv.suggest(f, u)
                out["moves"] += self._moves(sv.cids, du)
                XYZp = gd.xyz_from_balance(fp, anchor, XYZ[1], self.M)
                out["predicted_de_white"] = cm.delta_e_2000(cm.XYZ_to_Lab(XYZp, lab_ref), cm.XYZ_to_Lab(tgt_white, lab_ref))
        out["anchor"] = "rgb"[anchor]
        lum_ok = (not tgt_nits) or abs(out.get("lum_err_pct", 0)) <= self.target.gate_white_lum_pct
        out["ready"] = de <= 1.0 and lum_ok
        if not self.target.hdr:
            self.Lw = float(XYZ[1])
        return out

    def _anchor(self, XYZ) -> int:
        if self.s.anchor in ("r", "g", "b"):
            return "rgb".index(self.s.anchor)
        if self.top_anchor is not None:
            return self.top_anchor
        if self.s.sdr_white_nits is None:
            return 1  # max brightness: hold green (≈72% of luminance), move R and B
        rgb = gd.linear_rgb(XYZ, self.Minv)
        return int(np.argmin(rgb))  # numeric target: hold the weakest channel, reduce others (no clipping)

    # --- levels ---------------------------------------------------------
    def run_levels(self) -> dict:
        b = self.s.bits
        if self.target.hdr:
            lv = [float(cm.pq_inverse_eotf(n)) for n in (100, 200, 400, 600, 800, 1000, 1500, 2000, 4000, 10000)]
            ms = [self.measure(gray(v, b)) for v in lv]
            Ys = [m.XYZ[1] for m in ms]
            clip = Ys[-1]
            for v, Y, Yn in zip(lv, Ys, Ys[1:]):
                if Yn < Y * 1.01:
                    clip = Y
                    break
            self.hdr_peak = max(Ys)
            self.target.hdr_peak_nits = self.hdr_peak
            rows = [{"label": m.label, "signal_nits": float(cm.pq_eotf(v)), "Y": m.XYZ[1]} for m, v in zip(ms, lv)]
            msg = (f"Measured peak ≈ {self.hdr_peak:.0f} cd/m²; luminance stops rising at ≈ {clip:.0f} cd/m². "
                   f"Use this as the console 'max luminance' with HGiG.")
            return self._finish("levels", None, {"rows": rows, "peak": self.hdr_peak, "clip": clip, "messages": [msg],
                                                 "suggestion": {"moves": []}, "passed": True, "metric": None})
        nb = [gray(v, b) for v in (0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.075, 0.1)]
        nw = [gray(v, b) for v in (0.9, 0.95, 0.98, 1.0)]
        mb = [self.measure(p) for p in nb]
        mw = [self.measure(p) for p in nw]
        self.Lb = max(mb[0].XYZ[1], 0.0)
        self.Lw = mw[-1].XYZ[1]
        msgs, moves = [], []
        noise = max(0.0005, 0.02 * self.Lb)
        crushed = [p.label for p, m, mp in zip(nb[1:], mb[1:], mb[:-1]) if m.XYZ[1] <= mp.XYZ[1] + noise]
        low_ctrl = "black_level" if "black_level" in self.controls else ("shadow_detail" if "shadow_detail" in self.controls else None)
        if crushed and crushed[0] in ("1% gray", "2% gray", "3% gray"):
            msgs.append(f"Near-black steps not distinguishable: {', '.join(crushed)}. Black is crushed.")
            if low_ctrl:
                moves += self._moves([low_ctrl], [1])
            if mb[4].XYZ[1] <= mb[0].XYZ[1] + noise:
                msgs.append("Even 4% looks like 0%: likely an HDMI range mismatch. Set the TV's HDMI Black Level / "
                            "Video Range to match the Mac (try Auto, then Low/Limited vs Normal/Full).")
        tgt1 = self.target_Y(nb[1].rgb[0])
        if not crushed and mb[1].XYZ[1] > 1.6 * tgt1 + noise and low_ctrl:
            msgs.append("Near-black is lifted versus target.")
            moves += self._moves([low_ctrl], [-1])
        # white clipping (luminance and per channel)
        rgb95 = gd.linear_rgb(mw[1].XYZ, self.Minv)
        rgb100 = gd.linear_rgb(mw[3].XYZ, self.Minv)
        exp_ratio = (1.0 / 0.95) ** (2.2 if self.target.eotf != "bt1886" else 2.4)
        ratios = rgb100 / np.maximum(rgb95, 1e-9)
        if mw[3].XYZ[1] <= mw[2].XYZ[1] * 1.005:
            msgs.append("98% and 100% white measure the same: white is clipping.")
            if "contrast" in self.controls:
                moves += self._moves(["contrast"], [-1])
        for i, c in enumerate("rgb"):
            if ratios[i] < exp_ratio * 0.97 and ratios[i] < np.max(ratios) * 0.97:
                msgs.append(f"{('Red', 'Green', 'Blue')[i]} stops getting brighter near white (only +{(ratios[i]-1)*100:.1f}% "
                            f"from 95% to 100%) – bright details in that color would be lost.")
                if f"wb2.{c}_gain" in self.controls:
                    moves += self._moves([f"wb2.{c}_gain"], [-2])
        if not msgs:
            msgs.append("Black and white levels OK: every near-black and near-white step is distinct.")
        rows = [self.analyze(m) for m in mb + mw]
        return self._finish("levels", None, {"rows": rows, "messages": msgs, "suggestion": {"moves": moves},
                                             "passed": not moves, "metric": len(moves), "Lw": self.Lw, "Lb": self.Lb})

    # --- 2-point --------------------------------------------------------
    def run_wb2(self) -> dict:
        lo_v, hi_v = self._wb2_levels()
        mlo, mhi = self.measure(gray(lo_v, self.s.bits)), self.measure(gray(hi_v, self.s.bits))
        if not self.target.hdr and hi_v >= 0.99:
            self.Lw = mhi.XYZ[1]
        msgs = []
        if not self.target.hdr and hi_v < 0.99:
            m100 = self.measure(gray(1.0, self.s.bits))
            self.Lw = m100.XYZ[1]
            b_hi = gd.balance_percent(mhi.XYZ, self.Minv)
            b_100 = gd.balance_percent(m100.XYZ, self.Minv)
            for ch in range(3):
                if ch != self.top_anchor and b_100[ch] - b_hi[ch] < -1.5 and b_100[ch] < -1.0:
                    self.top_anchor = ch
                    name = ("Red", "Green", "Blue")[ch]
                    msgs.append(f"{name} can't go any higher at the bright end (it clips between {hi_v*100:.0f}% and 100%), "
                                f"so Nitpick keeps {name.lower()} where it is and lowers the other colors instead.")
        anchor = self._anchor(np.array(mhi.XYZ))
        sv = self._solver(("wb2", anchor), lambda: gd.two_point_solver(
            self._bounds_dict(), anchor, (lo_v, hi_v), self.priors))
        f = np.concatenate([gd.balance_features(mlo.XYZ, self.Minv, anchor), gd.balance_features(mhi.XYZ, self.Minv, anchor)])
        u = self._u(sv.cids)
        sv.observe(f, u)
        rows = [self.analyze(mlo), self.analyze(mhi)]
        des = [r["de_chroma"] for r in rows]
        du, fp = sv.suggest(f, u)
        pred = []
        for k, m in enumerate((mlo, mhi)):
            XYZp = gd.xyz_from_balance(fp[2 * k:2 * k + 2], anchor, m.XYZ[1], self.M)
            T = self.target_XYZ(m.rgb) * (m.XYZ[1] / max(self.target_XYZ(m.rgb)[1], 1e-9))
            ref = self.target.white_XYZ(self.Lw or m.XYZ[1]) if not self.target.hdr else self.target.white_XYZ(m.XYZ[1])
            pred.append(cm.delta_e_2000(cm.XYZ_to_Lab(XYZp, ref), cm.XYZ_to_Lab(T, ref)))
        passed = max(des) <= self.target.gate_gray_de
        moves = [] if passed else self._moves(sv.cids, du)
        return self._finish("wb2", None, {
            "rows": rows, "anchor": "rgb"[anchor], "metric": float(max(des)), "passed": passed, "messages": msgs,
            "suggestion": {"moves": moves, "predicted": float(max(pred)) if moves else float(max(des)),
                           "predicted_per_point": pred},
            "learned": sv.updates})

    def _wb2_levels(self):
        if self.target.hdr:
            hi = float(cm.pq_inverse_eotf(0.7 * (self.hdr_peak or 1000)))
            return float(cm.pq_inverse_eotf(10.0)), hi
        return self.s.wb2_low, self.s.wb2_high

    # --- EOTF / gamma -------------------------------------------------
    def run_eotf(self) -> dict:
        step = 10 if self.acc["gray_step"] >= 10 else 5
        lv = [i / 100 for i in range(step, 100, step)]
        if not self.target.hdr:
            self._measure_white_black()
        ms = [self.measure(gray(v, self.s.bits)) for v in lv]
        rows = [self.analyze(m) for m in ms]
        if self.target.hdr:
            use = [r for r in rows if r["target_Y"] < 0.6 * self.white_ref() and r["target_Y"] > 0.5]
            errs = [math.log(r["Y"] / r["target_Y"]) for r in use]
            f = np.array([float(np.mean(errs))]) if errs else np.array([0.0])
            worst = max((abs(r["lum_err_pct"]) for r in use), default=0.0)
            passed = worst <= self.target.gate_eotf_pct
            cid, slope, metric = "st2084", self.priors["pq_per_step"], worst
            fname = "mean ln(Y/Yt)"
        else:
            use = [r for r in rows if 0.1 <= r["rgb"][0] <= 0.9 and r.get("gamma")]
            errs = [r["gamma"] - r["target_gamma"] for r in use]
            f = np.array([float(np.mean(errs))]) if errs else np.array([0.0])
            worst = max((abs(e) for e in errs), default=0.0)
            passed = worst <= self.target.gate_gamma
            cid, slope, metric = "gamma", self.priors["gamma_per_step"], worst
            fname = "mean Δγ"
        moves, pred = [], metric
        if cid in self.controls and not passed:
            sv = self._solver(("eotf", cid), lambda: gd.scalar_solver(cid, self._bounds_dict(), slope, fname))
            u = self._u(sv.cids)
            sv.observe(f, u)
            du, fp = sv.suggest(f, u)
            moves = self._moves(sv.cids, du)
            pred = float(abs(fp[0])) if moves else metric
        msg = None
        if not passed and moves == [] and cid in self.controls and self.values.get(cid) in (self.controls[cid].min, self.controls[cid].max):
            msg = f"{self.controls[cid].label} is at its limit ({self.values[cid]}); the multipoint step will fix the remaining tracking."
        elif not passed and not moves:
            msg = ("Global gamma control can't get closer (or isn't available); the multipoint step will fix "
                   "tracking per point" if any(k.startswith("wbmp.") for k in self.controls) else
                   "No further global correction available on this TV.")
        return self._finish("eotf", None, {"rows": rows, "metric": float(metric), "passed": passed,
                                           "mean_error": float(f[0]), "messages": [msg] if msg else [],
                                           "suggestion": {"moves": moves, "predicted": pred}})

    # --- multipoint -----------------------------------------------------
    def wbmp_points(self) -> list[float]:
        pts = [p for p in wbmp_points(self.profile) if p > 0]
        every = self.acc["wbmp_every"]
        if every > 1 and pts:   # Samsung 2020 has no multipoint at all
            pts = pts[every - 1::every] if pts[-1] in pts[every - 1::every] else pts[every - 1::every] + [pts[-1]]
        # top-down: 100% defines white (and Lw); every lower point is then fitted to that white
        return sorted(pts, reverse=True)

    def run_wbmp(self, pct: float) -> dict:
        lvl = pct / 100.0
        if self.target.hdr:
            stim = lvl  # Samsung/LG HDR multipoint points are signal (PQ code) percentages
        else:
            stim = lvl
        m = self.measure(gray(stim, self.s.bits))
        return self._wbmp_eval(pct, stim, m)

    def _wbmp_eval(self, pct, stim, m) -> dict:
        if pct >= 100 and not self.target.hdr:
            self.Lw = m.XYZ[1]
        lum = self.s.multipoint_luminance and not (not self.target.hdr and pct >= 100 and self.s.sdr_white_nits is None)
        if self.target.hdr and self.target_Y(stim) >= 0.95 * self.white_ref():
            lum = False  # above the tone-map/clip point luminance can't track
        anchor = self.anchor_for_point(pct, m)
        msgs = []
        if anchor != 1:
            lum = False
            name = ("Red", "Green", "Blue")[anchor]
            msgs.append(f"{name} is already at its maximum at {pct:g}%, so Nitpick keeps it there and lowers the other "
                        f"two colors instead (costs a little brightness at the very top).")
        sv = self._solver(("wbmp", pct, lum, anchor), lambda: gd.multipoint_solver(
            self._bounds_dict(), f"{pct:g}", max(stim, 0.02), self.M, self.priors, lum, anchor))
        Yt = self.target_Y(stim)
        f = gd.balance_features(m.XYZ, self.Minv, anchor)
        if lum:
            f = np.append(f, math.log(max(m.XYZ[1], 1e-9) / max(Yt, 1e-9)))
        u = self._u(sv.cids)
        sv.observe(f, u)
        if anchor == 1:
            bal = gd.balance_percent(m.XYZ, self.Minv)
            for cid, eff in sv.efficacy().items():
                ch = "rgb".index(cid[-1]) if cid[-1] in "rgb" else None
                if ch is not None and ch != 1 and eff < 0.25 and bal[ch] < -0.5:
                    self.saturated[pct] = ch
                    return self._wbmp_eval(pct, stim, m)
        row = self.analyze(m)
        metric = row["de"] if lum else row["de_chroma"]
        passed = metric <= self.target.gate_gray_de
        du, fp = sv.suggest(f, u)
        Yp = Yt * math.exp(fp[2]) if lum else m.XYZ[1]
        XYZp = gd.xyz_from_balance(fp[:2], anchor, Yp, self.M)
        T = self.target_XYZ(m.rgb)
        if not lum:
            T = T * (m.XYZ[1] / max(T[1], 1e-9))
        ref = self.target.white_XYZ(self.Lw or Yt) if not self.target.hdr else self.target.white_XYZ(max(Yt, 1e-3))
        pred = cm.delta_e_2000(cm.XYZ_to_Lab(XYZp, ref), cm.XYZ_to_Lab(T, ref))
        moves = [] if passed else self._moves(sv.cids, du)
        moves += self._interpolate_skipped(pct, moves)
        return self._finish("wbmp", f"{pct:g}", {"rows": [row], "point": pct, "metric": float(metric), "passed": passed,
                                                 "with_luminance": lum, "messages": msgs, "anchor": "rgb"[anchor],
                                                 "suggestion": {"moves": moves, "predicted": float(pred) if moves else float(metric)}})

    def _interpolate_skipped(self, pct, moves) -> list[dict]:
        """Sparse plans: keep skipped points on a straight line between calibrated neighbors."""
        planned = sorted(self.wbmp_points())
        allpts = sorted(p for p in wbmp_points(self.profile) if p > 0)
        if len(planned) == len(allpts) or not moves:
            return []
        new_at = {mv["cid"]: mv["to"] for mv in moves}
        out = []
        idx = planned.index(pct) if pct in planned else None
        if idx is None:
            return []
        neighbors = [planned[idx - 1] if idx > 0 else 0.0, planned[idx + 1] if idx + 1 < len(planned) else None]
        for nb in neighbors:
            if nb is None:
                continue
            lo, hi = sorted((nb, pct))
            for q in (p for p in allpts if lo < p < hi):
                for ch in "rgb":
                    cid = f"wbmp.{q:g}.{ch}"
                    if cid not in self.controls:
                        continue
                    def val(pp):
                        if pp <= 0:
                            return 0.0
                        c = f"wbmp.{pp:g}.{ch}"
                        return new_at.get(c, self.values.get(c, 0))
                    v = int(round(val(lo) + (val(hi) - val(lo)) * (q - lo) / (hi - lo)))
                    cur = self.values.get(cid, 0)
                    if v != cur:
                        c = self.controls[cid]
                        out.append({"cid": cid, "label": c.label, "path": c.path, "from": cur, "to": v, "delta": v - cur,
                                    "text": f"{c.label} → {v}  (interpolated between {lo:g}% and {hi:g}%)",
                                    "confidence": c.confidence, "interpolated": True})
        return out

    def anchor_for_point(self, pct, m) -> int:
        """Hold green unless a deficient channel has proven saturated at this point."""
        if pct in self.saturated:
            return self.saturated[pct]
        if self.top_anchor is not None and pct >= 90 and not self.target.hdr:
            return self.top_anchor
        return 1

    # --- CMS -------------------------------------------------------------
    def cms_colors(self) -> list[str]:
        spec = self.profile.data.get("controls", {}).get("cms") or {}
        return [c.lower() for c in spec.get("colors", [])]

    def run_cms(self, color_name: str) -> dict:
        style = cms_style(self.profile)
        if not self.Lw and not self.target.hdr:
            self._measure_white_black()
        amp = self.s.cms_amp
        if self.target.hdr:
            amp = float(cm.pq_inverse_eotf(min(0.5 * (self.hdr_peak or 1000), 400)))
        p = pt.color(color_name, amp, self.s.bits)
        m = self.measure(p)
        row = self.analyze(m)
        XYZ, T = np.array(m.XYZ), self.target_XYZ(p.rgb)
        ref_Y = self.white_ref() if not self.target.hdr else self.target.target_Y_gray(amp, self.white_ref(), self.Lb)
        ref = self.target.white_XYZ(ref_Y)
        if style == "rgb":
            rgb_m = gd.linear_rgb(XYZ, self.Minv) / ref_Y
            rgb_t = gd.linear_rgb(T, self.Minv) / ref_Y
            f = rgb_m - rgb_t
            sv = self._solver(("cms", color_name), lambda: gd.cms_rgb_solver(self._bounds_dict(), color_name,
                                                                          float(np.max(rgb_t)), self.priors))
        else:
            f = gd.lch_features(XYZ, T, ref)
            sv = self._solver(("cms", color_name), lambda: gd.cms_lch_solver(self._bounds_dict(), color_name, self.priors))
        u = self._u(sv.cids)
        sv.observe(f, u)
        du, fp = sv.suggest(f, u)
        if style == "rgb":
            XYZp = self.M @ ((rgb_t + fp) * ref_Y)
            lab_p = cm.XYZ_to_Lab(XYZp, ref)
        else:
            lab_p = gd.lab_from_lch_features(fp, T, ref)
        pred = cm.delta_e_2000(lab_p, cm.XYZ_to_Lab(T, ref))
        metric = row["de"]
        passed = metric <= self.target.gate_color_de
        moves = [] if passed else self._moves(sv.cids, du)
        lch_m = cm.Lab_to_LCh(cm.XYZ_to_Lab(XYZ, ref))
        lch_t = cm.Lab_to_LCh(cm.XYZ_to_Lab(T, ref))
        return self._finish("cms", color_name, {
            "rows": [row], "color": color_name, "metric": float(metric), "passed": passed,
            "errors": {"dL": float(lch_m[0] - lch_t[0]), "dC": float(lch_m[1] - lch_t[1]),
                       "dh": float((lch_m[2] - lch_t[2] + 180) % 360 - 180)},
            "suggestion": {"moves": moves, "predicted": float(pred) if moves else float(metric)}})

    # ------------------------------------------------------------------
    # Dispatcher used by UI / tests
    # ------------------------------------------------------------------
    def run_step(self, step: str, key=None, progress=None) -> dict:
        if step == "setup":
            return self.setup_checklist()
        if step == "metercheck":
            return self.run_metercheck()
        if step == "warmup":
            return self.run_warmup(progress=progress)
        if step == "uniformity":
            return self.run_uniformity(int(key or 3))
        if step == "gaming":
            from .gaming import run_check
            res = run_check(self)
            return self._finish("gaming", None, {**res, "metric": None, "passed": res["behavior"] == "hgig",
                                                "suggestion": {"moves": []}})
        if step == "baseline":
            snap = self.run_sweep("baseline", progress=progress)
            return self._finish("baseline", None, {"summary": snap["summary"], "rows": snap["rows"], "metric": None})
        if step == "adjust":
            return self.adjust_read()
        if step == "levels":
            return self.run_levels()
        if step == "wb2":
            return self.run_wb2()
        if step == "eotf":
            return self.run_eotf()
        if step == "wbmp":
            return self.run_wbmp(float(key if key is not None else self.wbmp_points()[0]))
        if step == "cms":
            return self.run_cms(key or self.cms_colors()[0])
        if step == "verify":
            snap = self.run_sweep("final", progress=progress)
            base = self.snapshots.get("baseline")
            return self._finish("verify", None, {"summary": snap["summary"], "rows": snap["rows"],
                                                 "baseline": base["summary"] if base else None,
                                                 "scores": self.scores(),
                                                 "metric": snap["summary"]["gray_de"]["avg"],
                                                 "checklist": self.final_checklist(snap)})
        raise ValueError(step)

    def final_checklist(self, snap) -> list[dict]:
        """One line per area after the final check: reference / good / needs work, the worst spot,
        and the step (and point or color) that fixes it, so nobody has to hunt through the TV's menus."""
        t, rows = self.target, snap["rows"]
        has = lambda fam: any(k.startswith(fam + ".") for k in self.controls)  # noqa: E731
        grade = lambda v, ref, good: "reference" if v <= ref else "good" if v <= good else "needs_work"  # noqa: E731
        out = []

        def nearest_point(level):  # the multipoint point (as the TV labels it) closest to a measured level
            pts = self.wbmp_points()
            return f"{min(pts, key=lambda p: abs(p - level * 100)):g}" if pts else None

        grays = [r for r in rows if r.get("gray") and r["rgb"][0] >= 0.05 and r.get("de_chroma") is not None]
        if grays:
            w = max(grays, key=lambda r: r["de_chroma"])
            cast = ""
            if w.get("balance"):
                i = max(range(3), key=lambda k: abs(w["balance"][k]))
                cast = f", {'too much' if w['balance'][i] > 0 else 'not enough'} {('red', 'green', 'blue')[i]}"
            fix = ({"step": "wbmp", "key": nearest_point(w["rgb"][0])} if has("wbmp") else
                   {"step": "wb2", "key": None} if has("wb2") else None)
            out.append({"area": "Grays (white balance)", "status": grade(w["de_chroma"], 1.0, t.gate_gray_de_warn),
                        "worst": f"{w['label']}: ΔE {w['de_chroma']:.1f}{cast}", "value": w["de_chroma"], "fix": fix})

        if not t.hdr:
            g = [r for r in rows if r.get("gamma") and r.get("target_gamma") and 0.1 <= r["rgb"][0] <= 0.9]
            if g:
                w = max(g, key=lambda r: abs(r["gamma"] - r["target_gamma"]))
                d = w["gamma"] - w["target_gamma"]
                fix = ({"step": "wbmp", "key": nearest_point(w["rgb"][0])} if has("wbmp") and self.s.multipoint_luminance
                       else {"step": "eotf", "key": None})
                out.append({"area": "Brightness curve (gamma)", "status": grade(abs(d), 0.05, t.gate_gamma),
                            "worst": f"{w['label']}: gamma {w['gamma']:.2f} vs {w['target_gamma']:.2f} "
                                     f"({'too dark' if d > 0 else 'too bright'})", "value": abs(d), "fix": fix})
        else:
            h = [r for r in rows if r.get("gray") and r.get("lum_err_pct") is not None
                 and 0.5 < r["target_Y"] < 0.6 * self.white_ref()]
            if h:
                w = max(h, key=lambda r: abs(r["lum_err_pct"]))
                out.append({"area": "Brightness curve (HDR)", "status": grade(abs(w["lum_err_pct"]), 5.0, t.gate_eotf_pct),
                            "worst": f"{w['label']}: {w['lum_err_pct']:+.0f}% vs the HDR standard",
                            "value": abs(w["lum_err_pct"]), "fix": {"step": "eotf", "key": None}})

        # near-neutral ColorChecker chips (e.g. "White 9.5") are a white-balance matter, not something the CMS fixes
        cols = [r for r in rows if not r.get("gray") and r.get("de") is not None and max(r["rgb"]) - min(r["rgb"]) >= 0.02]
        if cols:
            w = max(cols, key=lambda r: r["de"])
            name = w["pid"].split("_")[0]
            fix = ({"step": "cms", "key": name if name in self.cms_colors() else None} if has("cms") else None)
            out.append({"area": "Colors", "status": grade(w["de"], t.gate_color_de, t.gate_color_de * 1.5),
                        "worst": f"{w['label']}: ΔE {w['de']:.1f}", "value": w["de"], "fix": fix})

        if not t.hdr and self.s.sdr_white_nits and self.Lw:
            e = (self.Lw / self.s.sdr_white_nits - 1) * 100
            out.append({"area": "White brightness", "status": grade(abs(e), 1.5, t.gate_white_lum_pct),
                        "worst": f"{self.Lw:.0f} nits vs {self.s.sdr_white_nits:.0f} wanted ({e:+.1f}%)",
                        "value": abs(e), "fix": {"step": "adjust", "key": None}})
        for r in out:
            if r["status"] == "reference":
                r["fix"] = None
        return out

    # ------------------------------------------------------------------
    # Time estimate
    # ------------------------------------------------------------------
    def read_time_model(self) -> tuple[float, float]:
        bright = [t for t, lvl in self.read_times if lvl >= 0.2]
        dark = [t for t, lvl in self.read_times if lvl < 0.1]
        return (float(np.median(bright)) if bright else 0.6, float(np.median(dark)) if dark else 3.0)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"version": 1, "settings": asdict(self.s), "profile": self.profile.id, "year": self.profile.year,
                "target": self.target.to_dict(), "values": self.values, "Lw": self.Lw, "Lb": self.Lb,
                "hdr_peak": self.hdr_peak, "history": self.history, "snapshots": self.snapshots,
                "results": self.results, "readings": [asdict(m) for m in self.readings],
                "top_anchor": self.top_anchor, "saturated": self.saturated, "uniformity": self.uniformity,
                "hgig_result": self.hgig_result, "app": self.app,
                "solvers": {repr(k): {"cids": s.cids, "J": s.J.tolist(), "updates": s.updates} for k, s in self.solvers.items()}}

    def save(self, path: str):
        tmp = f"{path}.tmp"   # a crash mid-write must not destroy the autosave of every finished step
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=1, default=_json_default)
        os.replace(tmp, path)

def restore(session: Session, d: dict):
    """Continue a saved session: TV values, results, snapshots and what the solvers learned."""
    s = session
    s.values.update({k: int(v) for k, v in d.get("values", {}).items() if k in s.controls})
    s.Lw, s.Lb, s.hdr_peak = d.get("Lw"), d.get("Lb") or 0.0, d.get("hdr_peak")
    s.history, s.snapshots, s.results = d.get("history", []), d.get("snapshots", {}), d.get("results", {})
    if d.get("target"):
        s.target = Target.from_dict(d["target"])
    s.top_anchor = d.get("top_anchor")
    s.saturated = {float(k): v for k, v in (d.get("saturated") or {}).items()}  # JSON keys come back as strings
    s.uniformity, s.hgig_result = d.get("uniformity"), d.get("hgig_result")
    s._saved_solvers = dict(d.get("solvers") or {})


def _json_default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def estimate_plan(session: Session, accuracy: str) -> dict:
    a = ACCURACY[accuracy]
    tb, td = session.read_time_model()
    vp = session.verification_patches(acc=a)

    def t_patch(p, reads=a["reads"]):
        tr = td if p.level < 0.1 else tb
        return a["settle"] + reads * tr

    sweep = sum(t_patch(p) for p in vp) + (len(vp) // a["drift_every"] + 1) * t_patch(gray(0.75)) if a["drift_every"] else sum(t_patch(p) for p in vp)
    steps = a["steps"]
    rounds = 2 if "baseline" not in steps else 3
    n_mp = len([p for p in wbmp_points(session.profile) if p > 0][a["wbmp_every"] - 1::a["wbmp_every"]]) if "wbmp" in steps else 0
    n_cms = len(session.cms_colors()) if "cms" in steps else 0
    tp = t_patch(gray(0.5))
    calib = rounds * (3 * tp + n_mp * tp + n_cms * tp + 9 * tp * ("eotf" in steps)) + (12 * tp if "levels" in steps else 0)
    sweeps = sweep * (2 if "baseline" in steps else 1)
    total = a["warmup_min"] * 60 + sweeps + calib + 30
    if session.profile.is_oled:
        total *= 1.11
    human = rounds * (3 + n_mp + n_cms) * 20  # ~20 s per remote-control adjustment round
    return {"accuracy": accuracy, "label": a["label"], "patches_per_sweep": len(vp), "reads_per_patch": a["reads"],
            "warmup_min": a["warmup_min"], "machine_minutes": round(total / 60, 1),
            "with_adjustments_minutes": round((total + human) / 60, 1), "read_s_bright": tb, "read_s_dark": td}
