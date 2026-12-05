"""Nitpick color math: a thin, unit-explicit facade over DisplayCAL's colormath.

All colorimetry (matrices, CIELAB, CIEDE2000, Robertson CCT, daylight/Planckian
locus, ICtCp, SMPTE ST 2084) comes from the vendored DisplayCAL module
`nitpick.vendor.displaycal_colormath` (GPL-3.0). This file only fixes the units
and conventions Nitpick uses everywhere:

* XYZ from the meter is absolute (cd/m^2).
* Stimulus / signal values are normalized code values in [0, 1].
* Linear RGB is relative to reference white (white = 1, 1, 1).

Two things DisplayCAL does not expose in this form are implemented here and
tested against the standards: the BT.1886 absolute EOTF formula (Annex 1) and
Duv (Krystek 1985 Planckian approximation, CIE 1960 uv).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .vendor import displaycal_colormath as dc

D65_xy = (0.3127, 0.3290)

# Nitpick gamut key -> DisplayCAL rgb_spaces name
GAMUTS = {
    "rec709": "Rec. 709",
    "rec2020": "Rec. 2020",
    "p3d65": "DCI P3 D65",
}


def gamut_matrix(name: str) -> np.ndarray:
    """Normalized primary matrix (linear RGB -> XYZ, white Y = 1), via DisplayCAL."""
    return np.array(dc.get_rgb_space(GAMUTS[name])[-1], dtype=float)


def gamut_primaries_xy(name: str):
    sp = dc.get_rgb_space(GAMUTS[name])
    return [(p[0], p[1]) for p in sp[2:5]]


def xy_to_XYZ(x: float, y: float, Y: float = 1.0) -> np.ndarray:
    return np.array(dc.xyY2XYZ(x, y, Y), dtype=float)


def XYZ_to_xy(XYZ) -> tuple[float, float]:
    X, Y, Z = (float(v) for v in XYZ)
    if X + Y + Z <= 0:
        return (float("nan"), float("nan"))
    x, y, _ = dc.XYZ2xyY(X, Y, Z)
    return (x, y)


def XYZ_to_Lab(XYZ, white_XYZ) -> np.ndarray:
    """CIELAB relative to an explicit (absolute) white. DisplayCAL's default is D50 — never rely on it."""
    W = [float(v) for v in white_XYZ]
    scale = W[1]
    wp = (W[0] / scale, 1.0, W[2] / scale)
    X, Y, Z = (float(v) / scale for v in XYZ)
    return np.array(dc.XYZ2Lab(X, Y, Z, whitepoint=wp, scale=1.0), dtype=float)


def Lab_to_LCh(lab) -> np.ndarray:
    return np.array(dc.Lab2LCHab(*[float(v) for v in lab]), dtype=float)


def LCh_to_Lab(lch) -> np.ndarray:
    return np.array(dc.LCHab2Lab(*[float(v) for v in lch]), dtype=float)


def delta_e_2000(lab1, lab2) -> float:
    return float(dc.delta(*[float(v) for v in lab1], *[float(v) for v in lab2], "2000")["E"])


# ---------------------------------------------------------------------------
# Transfer functions
# ---------------------------------------------------------------------------
def pq_eotf(E):
    """SMPTE ST 2084 signal [0,1] -> cd/m^2 (DisplayCAL special_pow(-2084))."""
    f = np.vectorize(lambda e: 10000.0 * dc.special_pow(min(max(float(e), 0.0), 1.0), -2084))
    out = f(E)
    return float(out) if np.ndim(out) == 0 else out


def pq_inverse_eotf(L):
    """cd/m^2 -> ST 2084 signal [0,1]."""
    f = np.vectorize(lambda l: dc.special_pow(min(max(float(l), 0.0), 10000.0) / 10000.0, 1.0 / -2084))
    out = f(L)
    return float(out) if np.ndim(out) == 0 else out


def bt1886_eotf(V, Lw: float, Lb: float):
    """ITU-R BT.1886 Annex 1 reference EOTF, absolute cd/m^2."""
    V = np.clip(np.asarray(V, dtype=float), 0.0, 1.0)
    g = 2.4
    Lw_r, Lb_r = Lw ** (1 / g), max(Lb, 0.0) ** (1 / g)
    a = (Lw_r - Lb_r) ** g
    b = Lb_r / (Lw_r - Lb_r)
    out = a * np.power(np.maximum(V + b, 0.0), g)
    return float(out) if out.ndim == 0 else out


def power_eotf(V, gamma: float, Lw: float, Lb: float = 0.0):
    """Power law with black added (what TVs call 'gamma 2.2', with real black)."""
    V = np.clip(np.asarray(V, dtype=float), 0.0, 1.0)
    out = Lb + (Lw - Lb) * np.power(V, gamma)
    return float(out) if out.ndim == 0 else out


def point_gamma(V: float, Y: float, Yw: float) -> float:
    """Point gamma log(Y/Yw)/log(V) — identical convention for target and measurement."""
    if V <= 0 or V >= 1 or Yw <= 0 or Y <= 0:
        return float("nan")
    return math.log(Y / Yw) / math.log(V)


# ---------------------------------------------------------------------------
# HDR difference metric: ICtCp / ΔE_ITP (BT.2124) via DisplayCAL XYZ2ICtCp
# ---------------------------------------------------------------------------
def XYZ_to_ICtCp(XYZ_abs) -> np.ndarray:
    X, Y, Z = (float(v) / 10000.0 for v in XYZ_abs)
    return np.array(dc.XYZ2ICtCp(X, Y, Z, clamp=False), dtype=float)


def delta_itp(XYZ1_abs, XYZ2_abs) -> float:
    I1, T1, P1 = XYZ_to_ICtCp(XYZ1_abs)
    I2, T2, P2 = XYZ_to_ICtCp(XYZ2_abs)
    return 720.0 * math.sqrt((I1 - I2) ** 2 + (0.5 * (T1 - T2)) ** 2 + (P1 - P2) ** 2)


# ---------------------------------------------------------------------------
# White point: CCT (Robertson, DisplayCAL), ΔE to locus (as DisplayCAL shows), Duv
# ---------------------------------------------------------------------------
def cct(x: float, y: float) -> float:
    v = dc.xyY2CCT(x, y)
    return float(v) if v else float("nan")


def locus_delta(x: float, y: float, daylight: bool = True) -> tuple[float, float]:
    """(CCT, ΔE*00 to daylight or Planckian locus) — DisplayCAL's interactive-adjustment readout."""
    T, d = dc.xy_CCT_delta(x, y, daylight=daylight, method=2000)
    return (float(T) if T else float("nan"), float(d["E"]) if d else float("nan"))


def _planck_uv(T: float) -> tuple[float, float]:
    u = (0.860117757 + 1.54118254e-4 * T + 1.28641212e-7 * T * T) / (1 + 8.42420235e-4 * T + 7.08145163e-7 * T * T)
    v = (0.317398726 + 4.22806245e-5 * T + 4.20481691e-8 * T * T) / (1 - 2.89741816e-5 * T + 1.61456053e-7 * T * T)
    return u, v


def duv(x: float, y: float) -> float:
    """Signed distance from the Planckian locus in CIE 1960 uv (> 0 = greenish)."""
    T = cct(x, y)
    if not math.isfinite(T):
        return float("nan")
    d = -2 * x + 12 * y + 3
    u, v = 4 * x / d, 6 * y / d
    # refine nearest locus point around Robertson CCT
    best = None
    for k in range(-200, 201):
        t = T * (1 + k * 0.0005)
        pu, pv = _planck_uv(t)
        dist = math.hypot(u - pu, v - pv)
        if best is None or dist < best[0]:
            best = (dist, pv)
    return math.copysign(best[0], v - best[1])


@dataclass
class ColorAnalysis:
    XYZ: np.ndarray
    x: float
    y: float
    Y: float
    cct: float
    duv: float


def analyze(XYZ) -> ColorAnalysis:
    XYZ = np.asarray(XYZ, dtype=float)
    x, y = XYZ_to_xy(XYZ)
    if XYZ[1] > 0 and math.isfinite(x):
        return ColorAnalysis(XYZ, x, y, float(XYZ[1]), cct(x, y), duv(x, y))
    return ColorAnalysis(XYZ, x, y, float(XYZ[1]), float("nan"), float("nan"))
