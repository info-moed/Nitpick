# Independent re-implementation used only to cross-check the vendored DisplayCAL math.
"""Colorimetry used by the calibration engine.

Everything is implemented directly with numpy so every formula is inspectable
and has a unit test against a published reference value (see tests/).

Conventions
-----------
* XYZ values from the meter are absolute (cd/m^2, Y = luminance).
* "Signal" / "stimulus" values are normalized code values in [0, 1].
* Linear RGB values are relative to the reference white (white = 1, 1, 1).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# ---------------------------------------------------------------------------
# Standard chromaticities
# ---------------------------------------------------------------------------
D65_xy = (0.3127, 0.3290)

PRIMARIES = {
    # name: (R xy, G xy, B xy)
    "rec709": ((0.640, 0.330), (0.300, 0.600), (0.150, 0.060)),
    "rec2020": ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046)),
    "p3d65": ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060)),
}


def xy_to_XYZ(x: float, y: float, Y: float = 1.0) -> np.ndarray:
    if y == 0:
        return np.zeros(3)
    return np.array([x * Y / y, Y, (1.0 - x - y) * Y / y])


def XYZ_to_xy(XYZ) -> tuple[float, float]:
    X, Y, Z = (float(v) for v in XYZ)
    s = X + Y + Z
    if s <= 0:
        return (float("nan"), float("nan"))
    return (X / s, Y / s)


def XYZ_to_uv_prime(XYZ) -> tuple[float, float]:
    X, Y, Z = (float(v) for v in XYZ)
    d = X + 15 * Y + 3 * Z
    if d <= 0:
        return (float("nan"), float("nan"))
    return (4 * X / d, 9 * Y / d)


def rgb_to_xyz_matrix(primaries, white_xy=D65_xy) -> np.ndarray:
    """Normalized primary matrix (SMPTE RP 177): linear RGB -> XYZ with white Y = 1."""
    P = np.column_stack([xy_to_XYZ(x, y, 1.0) for (x, y) in primaries])
    W = xy_to_XYZ(*white_xy, 1.0)
    S = np.linalg.solve(P, W)
    return P * S


def gamut_matrix(name: str, white_xy=D65_xy) -> np.ndarray:
    return rgb_to_xyz_matrix(PRIMARIES[name], white_xy)


# ---------------------------------------------------------------------------
# CIELAB and CIEDE2000
# ---------------------------------------------------------------------------
def _lab_f(t):
    d = 6.0 / 29.0
    return np.where(t > d ** 3, np.cbrt(t), t / (3 * d * d) + 4.0 / 29.0)


def XYZ_to_Lab(XYZ, white_XYZ) -> np.ndarray:
    XYZ = np.asarray(XYZ, dtype=float)
    Wn = np.asarray(white_XYZ, dtype=float)
    f = _lab_f(XYZ / Wn)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def Lab_to_LCh(lab) -> np.ndarray:
    L, a, b = lab
    return np.array([L, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360.0])


def LCh_to_Lab(lch) -> np.ndarray:
    L, C, h = lch
    return np.array([L, C * math.cos(math.radians(h)), C * math.sin(math.radians(h))])


def delta_e_2000(lab1, lab2, kL=1.0, kC=1.0, kH=1.0) -> float:
    """CIEDE2000 per Sharma, Wu & Dalal (2005)."""
    L1, a1, b1 = (float(v) for v in lab1)
    L2, a2, b2 = (float(v) for v in lab2)
    C1 = math.hypot(a1, b1)
    C2 = math.hypot(a2, b2)
    Cbar = (C1 + C2) / 2.0
    G = 0.5 * (1 - math.sqrt(Cbar ** 7 / (Cbar ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)

    def hp(a, b):
        if a == 0 and b == 0:
            return 0.0
        return math.degrees(math.atan2(b, a)) % 360.0

    h1p, h2p = hp(a1p, b1), hp(a2p, b2)
    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    else:
        dhp = h2p - h1p
        if dhp > 180:
            dhp -= 360
        elif dhp < -180:
            dhp += 360
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2.0))

    Lbp = (L1 + L2) / 2.0
    Cbp = (C1p + C2p) / 2.0
    if C1p * C2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2.0
    elif h1p + h2p < 360:
        hbp = (h1p + h2p + 360) / 2.0
    else:
        hbp = (h1p + h2p - 360) / 2.0

    T = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dtheta = 30 * math.exp(-(((hbp - 275) / 25.0) ** 2))
    RC = 2 * math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25.0 ** 7))
    SL = 1 + (0.015 * (Lbp - 50) ** 2) / math.sqrt(20 + (Lbp - 50) ** 2)
    SC = 1 + 0.045 * Cbp
    SH = 1 + 0.015 * Cbp * T
    RT = -math.sin(math.radians(2 * dtheta)) * RC
    return math.sqrt((dLp / (kL * SL)) ** 2 + (dCp / (kC * SC)) ** 2 + (dHp / (kH * SH)) ** 2
                     + RT * (dCp / (kC * SC)) * (dHp / (kH * SH)))


# ---------------------------------------------------------------------------
# Transfer functions
# ---------------------------------------------------------------------------
PQ_M1 = 2610.0 / 16384.0
PQ_M2 = 2523.0 / 4096.0 * 128.0
PQ_C1 = 3424.0 / 4096.0
PQ_C2 = 2413.0 / 4096.0 * 32.0
PQ_C3 = 2392.0 / 4096.0 * 32.0


def pq_eotf(E) -> np.ndarray:
    """SMPTE ST 2084: non-linear signal [0,1] -> luminance in cd/m^2."""
    E = np.clip(np.asarray(E, dtype=float), 0.0, 1.0)
    p = np.power(E, 1.0 / PQ_M2)
    num = np.maximum(p - PQ_C1, 0.0)
    den = PQ_C2 - PQ_C3 * p
    return 10000.0 * np.power(num / den, 1.0 / PQ_M1)


def pq_inverse_eotf(L) -> np.ndarray:
    """Luminance cd/m^2 -> PQ signal [0,1]."""
    Y = np.clip(np.asarray(L, dtype=float) / 10000.0, 0.0, 1.0)
    p = np.power(Y, PQ_M1)
    return np.power((PQ_C1 + PQ_C2 * p) / (1 + PQ_C3 * p), PQ_M2)


def bt1886_eotf(V, Lw: float, Lb: float) -> np.ndarray:
    """ITU-R BT.1886 reference EOTF, absolute output in cd/m^2."""
    V = np.clip(np.asarray(V, dtype=float), 0.0, 1.0)
    g = 2.4
    Lw_r, Lb_r = Lw ** (1 / g), max(Lb, 0.0) ** (1 / g)
    a = (Lw_r - Lb_r) ** g
    b = Lb_r / (Lw_r - Lb_r)
    return a * np.power(np.maximum(V + b, 0.0), g)


def power_eotf(V, gamma: float, Lw: float, Lb: float = 0.0) -> np.ndarray:
    """Pure power law with optional black added (display 'gamma 2.2' etc.)."""
    V = np.clip(np.asarray(V, dtype=float), 0.0, 1.0)
    return Lb + (Lw - Lb) * np.power(V, gamma)


def point_gamma(V: float, Y: float, Yw: float, Yb: float = 0.0, subtract_black: bool = False) -> float:
    """Effective point gamma: log(Y/Yw) / log(V). Same convention for target and measurement."""
    if V <= 0 or V >= 1 or Yw <= 0:
        return float("nan")
    if subtract_black:
        Y, Yw = Y - Yb, Yw - Yb
    if Y <= 0:
        return float("nan")
    return math.log(Y / Yw) / math.log(V)


# ---------------------------------------------------------------------------
# ICtCp / ΔITP (ITU-R BT.2100, BT.2124)
# ---------------------------------------------------------------------------
_M2020 = gamut_matrix("rec2020")
_M2020_INV = np.linalg.inv(_M2020)
_RGB2LMS = np.array([[1688, 2146, 262], [683, 2951, 462], [99, 309, 3688]]) / 4096.0
_LMS2ICTCP = np.array([[2048, 2048, 0], [6610, -13613, 7003], [17933, -17390, -543]]) / 4096.0


def XYZ_to_ICtCp(XYZ_abs) -> np.ndarray:
    """Absolute XYZ (cd/m^2, D65) -> ICtCp (PQ based)."""
    rgb = _M2020_INV @ np.asarray(XYZ_abs, dtype=float)
    lms = _RGB2LMS @ np.maximum(rgb, 0.0)
    lmsp = pq_inverse_eotf(lms)
    return _LMS2ICTCP @ lmsp


def delta_itp(XYZ1_abs, XYZ2_abs) -> float:
    """ITU-R BT.2124 ΔE_ITP. ~1 ≈ one just-noticeable difference."""
    I1, T1, P1 = XYZ_to_ICtCp(XYZ1_abs)
    I2, T2, P2 = XYZ_to_ICtCp(XYZ2_abs)
    return 720.0 * math.sqrt((I1 - I2) ** 2 + (0.5 * (T1 - T2)) ** 2 + (P1 - P2) ** 2)


# ---------------------------------------------------------------------------
# CCT / Duv (Krystek 1985 Planckian approximation in CIE 1960 uv)
# ---------------------------------------------------------------------------
def _planck_uv(T: float) -> tuple[float, float]:
    u = (0.860117757 + 1.54118254e-4 * T + 1.28641212e-7 * T * T) / (1 + 8.42420235e-4 * T + 7.08145163e-7 * T * T)
    v = (0.317398726 + 4.22806245e-5 * T + 4.20481691e-8 * T * T) / (1 - 2.89741816e-5 * T + 1.61456053e-7 * T * T)
    return u, v


def xy_to_uv1960(x: float, y: float) -> tuple[float, float]:
    d = -2 * x + 12 * y + 3
    return 4 * x / d, 6 * y / d


def cct_duv(x: float, y: float) -> tuple[float, float]:
    """Return (CCT in K, Duv). Valid ~1000–15000 K. Duv > 0 = above locus (greenish)."""
    if not (math.isfinite(x) and math.isfinite(y)):
        return float("nan"), float("nan")
    u, v = xy_to_uv1960(x, y)

    def dist(T):
        pu, pv = _planck_uv(T)
        return math.hypot(u - pu, v - pv)

    lo, hi = math.log(1000.0), math.log(25000.0)
    g = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - g * (b - a), a + g * (b - a)
    for _ in range(80):
        if dist(math.exp(c)) < dist(math.exp(d)):
            b = d
        else:
            a = c
        c, d = b - g * (b - a), a + g * (b - a)
    T = math.exp((a + b) / 2)
    pu, pv = _planck_uv(T)
    duv = math.copysign(math.hypot(u - pu, v - pv), v - pv)
    return T, duv


def cct_mccamy(x: float, y: float) -> float:
    n = (x - 0.3320) / (0.1858 - y)
    return 449 * n ** 3 + 3525 * n ** 2 + 6823.3 * n + 5520.33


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
    T, duv = cct_duv(x, y) if XYZ[1] > 0 else (float("nan"), float("nan"))
    return ColorAnalysis(XYZ, x, y, float(XYZ[1]), T, duv)
