"""A deliberately mis-calibrated simulated TV with Samsung-style controls.

Used for offline testing of the full measure -> suggest -> apply -> re-test loop.
It is not a physical model of any real panel; it only needs controls that
interact the way real ones do (gain vs offset coupling, clipping, CMS cross-talk,
black lift, unknown per-step sensitivity) so the solver's learning is exercised.
"""
from __future__ import annotations

import numpy as np

from . import colormath as cm

MP_POINTS = [p / 100 for p in range(5, 101, 5)]   # 20-point white balance
CMS_COLORS = ["red", "green", "blue", "cyan", "magenta", "yellow"]


class VirtualTV:
    def __init__(self, hdr: bool = False, seed: int = 0, oled: bool = False):
        rng = np.random.default_rng(seed)
        self.hdr, self.oled = hdr, oled
        base = "p3d65" if hdr else "rec709"
        prim = cm.gamut_primaries_xy(base)
        # factory gamut error
        jitter = rng.normal(0, 0.006, (3, 2))
        self.M_native = _matrix_from_primaries([tuple(np.add(p, j)) for p, j in zip(prim, jitter)])
        self.channel_mult = np.array([1.07, 1.0, 0.90])        # warm/green-ish factory white
        self.native_gamma = 2.32
        self.low_end_bias = np.array([0.004, 0.0, -0.003])       # tints near black
        self.peak_hdr = 820.0
        self.controls = {"backlight": 40, "black_level": 0, "contrast": 45, "gamma": 0, "st2084": 0}
        for c in "rgb":
            self.controls[f"wb2.{c}_offset"] = 0
            self.controls[f"wb2.{c}_gain"] = 0
            for p in MP_POINTS:
                self.controls[f"wbmp.{round(p*100)}.{c}"] = 0
        for col in CMS_COLORS:
            for c in "rgb":
                self.controls[f"cms.{col}.{c}"] = 0
        self.signal = np.zeros(3)  # what is on screen (gamut coordinates)
        self.window_pct = 10

    # --------------------------------------------------------------
    def set(self, cid: str, value: int):
        if cid not in self.controls:
            raise KeyError(cid)
        self.controls[cid] = int(value)

    def show(self, rgb_signal, window_pct: int = 10, pos=(0.5, 0.5)):
        self.signal = np.asarray(rgb_signal, dtype=float)
        self.window_pct = window_pct
        self.pos = pos

    # --------------------------------------------------------------
    def _drive(self, v: np.ndarray) -> np.ndarray:
        c = self.controls
        out = np.empty(3)
        for i, ch in enumerate("rgb"):
            x = v[i]
            g, o = c[f"wb2.{ch}_gain"], c[f"wb2.{ch}_offset"]
            # gain: mostly multiplicative, slightly more effective high
            x = x * (1 + 0.0035 * g * (0.6 + 0.4 * x))
            # offset: additive, fading towards white
            x = x + 0.0022 * o * max(1 - x, 0.0) ** 1.5
            # 20-point: piecewise-linear additive correction
            pts = [0.0] + MP_POINTS
            vals = [0.0] + [c[f"wbmp.{round(p*100)}.{ch}"] for p in MP_POINTS]
            x = x + 0.0011 * np.interp(v[i], pts, vals)
            out[i] = x
        # Brightness (black level) lifts everything slightly
        out = out + 0.0025 * c["black_level"] * (1 - out) ** 3
        return np.clip(out, 0.0, 1.0)

    def _cms(self, sig: np.ndarray, lin: np.ndarray) -> np.ndarray:
        r, g, b = sig
        w = {
            "red": max(0.0, r - max(g, b)), "green": max(0.0, g - max(r, b)), "blue": max(0.0, b - max(r, g)),
            "yellow": max(0.0, min(r, g) - b), "cyan": max(0.0, min(g, b) - r), "magenta": max(0.0, min(r, b) - g),
        }
        add = np.zeros(3)
        for col in CMS_COLORS:
            if w[col] <= 0:
                continue
            s = np.array([self.controls[f"cms.{col}.{c}"] for c in "rgb"], dtype=float)
            add += 0.0045 * s * w[col] ** 2.2
        return np.clip(lin + add, 0, None)

    def current_XYZ(self) -> np.ndarray:
        sig = self.signal
        d = self._drive(sig)
        if self.hdr:
            nits = cm.pq_eotf(d) * (1 + 0.03 * self.controls["st2084"]) * 1.06
            # soft roll-off to the panel peak
            knee = 0.75 * self.peak_hdr
            nits = np.where(nits > knee, knee + (self.peak_hdr - knee) * np.tanh((nits - knee) / (self.peak_hdr - knee)), nits)
            lin = nits * self.channel_mult
            lin = self._cms(sig, lin / 100.0) * 100.0
            black = 0.0001 if self.oled else 0.02
            return self.M_native @ lin + cm.xy_to_XYZ(0.30, 0.31, black)
        Lw = 9.0 * self.controls["backlight"] + 30.0           # cd/m^2 at 100% with neutral settings
        gamma = self.native_gamma - 0.07 * self.controls["gamma"]
        lin = self.channel_mult * np.power(d, gamma)
        lin = lin + self.low_end_bias * np.exp(-d * 25) * ((d > 0) if self.oled else 1)   # low-end tint; OLED black is off
        lin = np.clip(lin, 0, 1.08)
        lin = self._cms(sig, lin)
        black = (0.0001 if self.oled else Lw * 0.00035) + 0.0007 * max(self.controls["black_level"], 0)
        x, y = getattr(self, "pos", (0.5, 0.5))
        r2 = (x - 0.5) ** 2 + (y - 0.5) ** 2
        vign = 1 - 0.25 * r2 * 2            # up to ~12% darker in corners
        tint = np.array([1 + 0.03 * r2 * 2 * (x - 0.5) * 2, 1.0, 1 - 0.02 * r2 * 2])
        return self.M_native @ (lin * tint * Lw * vign) + cm.xy_to_XYZ(0.295, 0.305, black)


def _matrix_from_primaries(prims, white_xy=cm.D65_xy):
    P = np.column_stack([cm.xy_to_XYZ(x, y, 1.0) for (x, y) in prims])
    W = cm.xy_to_XYZ(*white_xy, 1.0)
    return P * np.linalg.solve(P, W)
