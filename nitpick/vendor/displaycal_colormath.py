# Vendored from DisplayCAL (https://github.com/eoyilmaz/displaycal-py3),
# DisplayCAL/colormath.py, GNU GPL v3. Copyright (c) Florian Hoech and
# DisplayCAL contributors. Modifications for Nitpick (marked "Nitpick:"):
#   - DEBUG flag inlined instead of importing DisplayCAL.debughelpers
#   - Argyll version lookup for the Lpt observer made optional
#   - trimmed to the functions Nitpick calls and what they need; the rest is upstream
"""Diverse color mathematical functions.

Note:

In most cases, unless otherwise stated RGB is R'G'B' (gamma-compressed)
"""
from __future__ import annotations
import math
import warnings
from typing import TYPE_CHECKING, Any, Callable, overload
import numpy
if TYPE_CHECKING:
    from typing import Self
def cache(f: Callable) -> Callable[..., Any]:
    """Decorator to convert list arguments to tuples and cache.

    Args:
        f (Callable): The function to wrap.
    """

    def wrapper(*args, **kwargs) -> Any:  # noqa: ANN401
        cache_hash = (
            ((tuple(arg) if isinstance(arg, (list, tuple)) else arg for arg in args)),
            (
                (key, tuple(kwargs[key]))
                if isinstance(kwargs[key], (list, tuple))
                else kwargs[key]
                for key in kwargs
            ),
        )
        if not hasattr(f, "cache"):
            f.cache = {}
        if cache_hash in f.cache:
            return f.cache[cache_hash]

        result = f(*args, **kwargs)
        f.cache[cache_hash] = result
        return result

    return wrapper


LSTAR_E = 216.0 / 24389.0  # Intent of CIE standard, actual CIE standard = 0.008856
LSTAR_K = 24389.0 / 27.0  # Intent of CIE standard, actual CIE standard = 903.3
REC709_K0 = 0.081  # 0.099 / (1.0 / 0.45 - 1)
REC709_P = 4.5  # get_transfer_function_phi(0.099, 1.0 / 0.45)
SMPTE240M_K0 = 0.0913  # 0.1115 / (1.0 / 0.45 - 1)
SMPTE240M_P = 4.0  # get_transfer_function_phi(0.1115, 1.0 / 0.45)
SMPTE2084_M1 = (2610.0 / 4096) * 0.25
SMPTE2084_M2 = (2523.0 / 4096) * 128
SMPTE2084_C1 = 3424.0 / 4096
SMPTE2084_C2 = (2413.0 / 4096) * 32
SMPTE2084_C3 = (2392.0 / 4096) * 32
SRGB_K0 = 0.04045  # 0.055 / (2.4 - 1)
SRGB_P = 12.92  # get_transfer_function_phi(0.055, 2.4)
def special_pow(a: float, b: float, slope_limit: float = 0) -> float:
    """Wrapper for power, Rec. 601/709, SMPTE 240M, sRGB and L* functions.

    Positive b = power, -2.4 = sRGB, -3.0 = L*, -240 = SMPTE 240M,
    -601 = Rec. 601, -709 = Rec. 709 (Rec. 601 and 709 transfer functions are
    identical)

    Args:
        a (float): Input value.
        b (float): Exponent, transfer function or gamma.
        slope_limit (float, optional): Slope limit for power curve, defaults to
            0.

    Returns:
        float: Output value.
    """
    if b >= 0.0:
        # Power curve
        if a < 0.0:
            if slope_limit:
                return min(-math.pow(-a, b), a / slope_limit)
            return -math.pow(-a, b)
        if slope_limit:
            return max(math.pow(a, b), a / slope_limit)
        return math.pow(a, b)

    sign_scale = -1.0 if a < 0.0 else 1.0
    a = abs(a)

    v = {
        1.0 / -601:
        # XYZ -> RGB, Rec. 601/709 TRC
        (a * REC709_P)
        if (a < REC709_K0 / REC709_P)
        else (1.099 * math.pow(a, 0.45) - 0.099),
        1.0 / -709:
        # XYZ -> RGB, Rec. 601/709 TRC
        (a * REC709_P)
        if (a < REC709_K0 / REC709_P)
        else (1.099 * math.pow(a, 0.45) - 0.099),
        1.0 / -240:
        # XYZ -> RGB, SMPTE 240M TRC
        (a * SMPTE240M_P)
        if (a < SMPTE240M_K0 / SMPTE240M_P)
        else (1.1115 * math.pow(a, 0.45) - 0.1115),
        1.0 / -3.0:
        # XYZ -> RGB, L* TRC
        0.01 * a * LSTAR_K if a <= LSTAR_E else 1.16 * math.pow(a, 1.0 / 3.0) - 0.16,
        1.0 / -2.4:
        # XYZ -> RGB, sRGB TRC
        (a * SRGB_P)
        if (a <= SRGB_K0 / SRGB_P)
        else (1.055 * math.pow(a, 1.0 / 2.4) - 0.055),
        1.0 / -2084:
        # XYZ -> RGB, SMPTE 2084 (PQ)
        ((2413.0 * (a**SMPTE2084_M1) + 107) / (2392.0 * (a**SMPTE2084_M1) + 128))
        ** SMPTE2084_M2,
        -2.4:
        # RGB -> XYZ, sRGB TRC
        a / SRGB_P if a <= SRGB_K0 else math.pow((a + 0.055) / 1.055, 2.4),
        -3.0:
        # RGB -> XYZ, L* TRC
        # E * K * 0.01
        100.0 * a / LSTAR_K if a <= 0.08 else math.pow((a + 0.16) / 1.16, 3.0),
        -240:
        # RGB -> XYZ, SMPTE 240M TRC
        (
            a / SMPTE240M_P
            if a < SMPTE240M_K0
            else math.pow((0.1115 + a) / 1.1115, 1.0 / 0.45)
        ),
        -601:
        # RGB -> XYZ, Rec. 601/709 TRC
        a / REC709_P if a < REC709_K0 else math.pow((a + 0.099) / 1.099, 1.0 / 0.45),
        -709:
        # RGB -> XYZ, Rec. 601/709 TRC
        a / REC709_P if a < REC709_K0 else math.pow((a + 0.099) / 1.099, 1.0 / 0.45),
        -2084:
        # RGB -> XYZ, SMPTE 2084 (PQ)
        # See https://www.smpte.org/sites/default/files/2014-05-06-EOTF-Miller-1-2-handout.pdf
        (
            max(a ** (1.0 / SMPTE2084_M2) - SMPTE2084_C1, 0)
            / (SMPTE2084_C2 - SMPTE2084_C3 * a ** (1.0 / SMPTE2084_M2))
        )
        ** (1.0 / SMPTE2084_M1),
    }.get(b)
    if v is None:
        raise ValueError(f"Invalid gamma {b!r}")

    return v * sign_scale


rgb_spaces = {
    "ACES": (
        1.0,
        (0.95265, 1.0, 1.00883),
        (0.7347, 0.2653, 0.343961),
        (0.0000, 1.0000, 0.728164),
        (0.0001, -0.0770, -0.072125),
    ),
    "ACEScg": (
        1.0,
        (0.95265, 1.0, 1.00883),
        (0.7130, 0.2930, 0.272230),
        (0.1650, 0.8300, 0.674080),
        (0.1280, 0.0440, 0.053690),
    ),
    "Adobe RGB (1998)": (
        2 + 51 / 256.0,
        "D65",
        (0.6400, 0.3300, 0.297361),
        (0.2100, 0.7100, 0.627355),
        (0.1500, 0.0600, 0.075285),
    ),
    "Apple RGB": (
        1.8,
        "D65",
        (0.6250, 0.3400, 0.244634),
        (0.2800, 0.5950, 0.672034),
        (0.1550, 0.0700, 0.083332),
    ),
    "Best RGB": (
        2.2,
        "D50",
        (0.7347, 0.2653, 0.228457),
        (0.2150, 0.7750, 0.737352),
        (0.1300, 0.0350, 0.034191),
    ),
    "Beta RGB": (
        2.2,
        "D50",
        (0.6888, 0.3112, 0.303273),
        (0.1986, 0.7551, 0.663786),
        (0.1265, 0.0352, 0.032941),
    ),
    "Bruce RGB": (
        2.2,
        "D65",
        (0.6400, 0.3300, 0.240995),
        (0.2800, 0.6500, 0.683554),
        (0.1500, 0.0600, 0.075452),
    ),
    "CIE RGB": (
        2.2,
        "E",
        (0.7350, 0.2650, 0.176204),
        (0.2740, 0.7170, 0.812985),
        (0.1670, 0.0090, 0.010811),
    ),
    "ColorMatch RGB": (
        1.8,
        "D50",
        (0.6300, 0.3400, 0.274884),
        (0.2950, 0.6050, 0.658132),
        (0.1500, 0.0750, 0.066985),
    ),
    # "DCDM X'Y'Z'": (
    #     2.6,
    #     "E",
    #     (1.0000, 0.0000, 0.000000),
    #     (0.0000, 1.0000, 1.000000),
    #     (0.0000, 0.0000, 0.000000)
    # ),
    "DCI P3": (
        2.6,
        (0.89459, 1.0, 0.95442),
        (0.6800, 0.3200, 0.209475),
        (0.2650, 0.6900, 0.721592),
        (0.1500, 0.0600, 0.068903),
    ),
    "DCI P3 D65": (
        2.6,
        "D65",
        (0.6800, 0.3200, 0.209475),
        (0.2650, 0.6900, 0.721592),
        (0.1500, 0.0600, 0.068903),
    ),
    "Don RGB 4": (
        2.2,
        "D50",
        (0.6960, 0.3000, 0.278350),
        (0.2150, 0.7650, 0.687970),
        (0.1300, 0.0350, 0.033680),
    ),
    "ECI RGB": (
        1.8,
        "D50",
        (0.6700, 0.3300, 0.320250),
        (0.2100, 0.7100, 0.602071),
        (0.1400, 0.0800, 0.077679),
    ),
    "ECI RGB v2": (
        -3.0,
        "D50",
        (0.6700, 0.3300, 0.320250),
        (0.2100, 0.7100, 0.602071),
        (0.1400, 0.0800, 0.077679),
    ),
    "Ekta Space PS5": (
        2.2,
        "D50",
        (0.6950, 0.3050, 0.260629),
        (0.2600, 0.7000, 0.734946),
        (0.1100, 0.0050, 0.004425),
    ),
    "NTSC 1953": (
        2.2,
        "C",
        (0.6700, 0.3300, 0.298839),
        (0.2100, 0.7100, 0.586811),
        (0.1400, 0.0800, 0.114350),
    ),
    "PAL/SECAM": (
        2.2,
        "D65",
        (0.6400, 0.3300, 0.222021),
        (0.2900, 0.6000, 0.706645),
        (0.1500, 0.0600, 0.071334),
    ),
    "ProPhoto RGB": (
        1.8,
        "D50",
        (0.7347, 0.2653, 0.288040),
        (0.1596, 0.8404, 0.711874),
        (0.0366, 0.0001, 0.000086),
    ),
    "Rec. 709": (
        -709,
        "D65",
        (0.6400, 0.3300, 0.212656),
        (0.3000, 0.6000, 0.715158),
        (0.1500, 0.0600, 0.072186),
    ),
    "Rec. 2020": (
        -709,
        "D65",
        (0.7080, 0.2920, 0.262694),
        (0.1700, 0.7970, 0.678009),
        (0.1310, 0.0460, 0.059297),
    ),
    "SMPTE-C": (
        2.2,
        "D65",
        (0.6300, 0.3400, 0.212395),
        (0.3100, 0.5950, 0.701049),
        (0.1550, 0.0700, 0.086556),
    ),
    "SMPTE 240M": (
        -240,
        "D65",
        (0.6300, 0.3400, 0.212395),
        (0.3100, 0.5950, 0.701049),
        (0.1550, 0.0700, 0.086556),
    ),
    "sRGB": (
        -2.4,
        "D65",
        (0.6400, 0.3300, 0.212656),
        (0.3000, 0.6000, 0.715158),
        (0.1500, 0.0600, 0.072186),
    ),
    "Wide Gamut RGB": (
        2.2,
        "D50",
        (0.7350, 0.2650, 0.258187),
        (0.1150, 0.8260, 0.724938),
        (0.1570, 0.0180, 0.016875),
    ),
}
def cbrt(x: float) -> float:
    """Cube root.

    Args:
        x (float): Input value.

    Returns:
        float: Cube root of x.
    """
    return math.pow(x, 1.0 / 3.0) if x >= 0 else -math.pow(-x, 1.0 / 3.0)


def avg(*args: list[float]) -> float:
    """Average of a list of numbers.

    Args:
        *args (list[float]): A list of numbers.

    Returns:
        float: Average of the numbers.
    """
    return float(sum(args)) / len(args)


# This is much faster than the old implementation
def interp(
    x: float | list,
    xp: list,
    fp: list,
    left: None | float = None,
    right: None | float = None,
    period: None | float = None,
) -> float | list:
    """One-dimensional linear interpolation similar to numpy.interp.

    Values do NOT have to be monotonically increasing
    interp(0, [0, 0], [0, 1]) will return 0

    Args:
        x (float or list): The x value(s) to interpolate.
        xp (list): The x-coordinates of the data points.
        fp (list): The y-coordinates of the data points.
        left (float, optional): Value to return for x < xp[0]. Defaults to None.
        right (float, optional): Value to return for x > xp[-1]. Defaults to None.
        period (float, optional): Periodicity of the interpolation. Defaults to None.

    Returns:
        float | list: Interpolated value(s).
    """
    # TODO: This function overrides the class implementation (Interp) and forces to use
    #       numpy.interp all the time, and it is kind of rude in that manner.
    #       Please respect the previous implementation, but use nump.interp again.
    return numpy.interp(x, xp, fp, left, right, period)


def delta(
    L1: float,  # noqa: N803
    a1: float,
    b1: float,
    L2: float,  # noqa: N803
    a2: float,
    b2: float,
    method: str = "1976",
    p1: None | float = None,
    p2: None | float = None,
    p3: None | float = None,
    cie94_use_symmetric_chrominance: bool = True,
) -> dict:
    """Compute the delta of two samples.

    - CIE 1994 & CMC calculation code derived from formulas on
        www.brucelindbloom.com
    - CIE 1994 code uses some alterations seen on
        www.farbmetrik-gall.de/cielab/korrcielab/cie94.html
        (see notes in code below)
    - CIE 2000 calculation code derived from Excel spreadsheet available at
        www.ece.rochester.edu/~gsharma/ciede2000

    p1, p2, p3 arguments have different meaning for each calculation method:

        CIE 1994: If p1 is not None, calculation will be adjusted for
                  textiles, otherwise graphics arts (default if p1 is not set)
        CMC(l:c): p1 equals l (lightness) weighting factor and p2 equals c
                  (chroma) weighting factor.
                  Commonly used values are CMC(1:1) for perceptability
                  (default if p1 and p2 are not set) and CMC(2:1) for
                  acceptability
        CIE 2000: p1 becomes kL (lightness) weighting factor, p2 becomes
                  kC (chroma) weighting factor and p3 becomes kH (hue)
                  weighting factor (all three default to 1 if not set)

    Args:
        L1 (float): Lightness of first sample
        a1 (float): a* value of first sample
        b1 (float): b* value of first sample
        L2 (float): Lightness of second sample
        a2 (float): a* value of second sample
        b2 (float): b* value of second sample
        method (str): Method to use for delta calculation.
            Can be "CIE94", "CMC", "CIE2K" or "CIE76". Defaults to "CIE76".
        p1 (float): Parameter 1
            - for CIE94, if not None, adjusts calculation for textiles,
              otherwise for graphics arts (default if p1 is not set)
            - for CMC, equals l (lightness) weighting factor (default if p1 is
                not set)
            - for CIE2K, equals kL (lightness) weighting factor (default if p1
                is not set)
        p2 (float): Parameter 2
            - for CIE94, not used (default if p2 is not set)
            - for CMC, equals c (chroma) weighting factor (default if p2 is not
                set)
            - for CIE2K, equals kC (chroma) weighting factor (default if p2 is
                not set)
        p3 (float): Parameter 3
            - for CIE94, not used (default if p3 is not set)
            - for CMC, not used (default if p3 is not set)
            - for CIE2K, equals kH (hue) weighting factor (default if p3 is not
                set)
        cie94_use_symmetric_chrominance (bool):
            If True, CIE94 will use symmetric chrominance calculation.
            If False, it will use asymmetric chrominance calculation.
            Defaults to True.

    Returns:
        dict: A dictionary containing the delta E value and the method used.
            The dictionary will have the following keys:
                - "E": The calculated delta E value.
                - "L": The difference in lightness between the two samples.
                - "C": The difference in chroma between the two samples.
                - "H": The difference in hue between the two samples.
                - "a": The a* value of the first sample.
                - "b": The b* value of the first sample.
                - "Lw": The lightness difference adjusted for the method used.
                - "Cw": The chroma difference adjusted for the method used.
                - "Hw": The hue difference adjusted for the method used.
    """
    method = method.lower() if isinstance(method, str) else str(int(method))
    if method in ("94", "1994", "cie94", "cie1994"):
        textiles = p1
        dl = L2 - L1
        c1 = math.sqrt(math.pow(a1, 2) + math.pow(b1, 2))
        c2 = math.sqrt(math.pow(a2, 2) + math.pow(b2, 2))
        dc = c2 - c1
        dh2 = math.pow(a1 - a2, 2) + math.pow(b1 - b2, 2) - math.pow(dc, 2)
        dh = math.sqrt(dh2) if dh2 > 0 else 0
        sl = 1.0
        k1 = 0.048 if textiles else 0.045
        k2 = 0.014 if textiles else 0.015
        c_ = math.sqrt(c1 * c2) if cie94_use_symmetric_chrominance else c1
        sc = 1.0 + k1 * c_
        sh = 1.0 + k2 * c_
        kl = 2.0 if textiles else 1.0
        kc = 1.0
        kh = 1.0
        dlw, dcw, dhw = dl / (kl * sl), dc / (kc * sc), dh / (kh * sh)
        de = math.sqrt(math.pow(dlw, 2) + math.pow(dcw, 2) + math.pow(dhw, 2))
    elif method in ("cmc(2:1)", "cmc21", "cmc(1:1)", "cmc11", "cmc"):
        if method in ("cmc(2:1)", "cmc21"):
            p1 = 2.0
        l = p1 if isinstance(p1, (float, int)) else 1.0
        c = p2 if isinstance(p2, (float, int)) else 1.0
        dl = L2 - L1
        c1 = math.sqrt(math.pow(a1, 2) + math.pow(b1, 2))
        c2 = math.sqrt(math.pow(a2, 2) + math.pow(b2, 2))
        dc = c2 - c1
        dh2 = math.pow(a1 - a2, 2) + math.pow(b1 - b2, 2) - math.pow(dc, 2)
        dh = math.sqrt(dh2) if dh2 > 0 else 0
        sl = 0.511 if L1 < 16 else (0.040975 * L1) / (1 + 0.01765 * L1)
        sc = (0.0638 * c1) / (1 + 0.0131 * c1) + 0.638
        f = math.sqrt(math.pow(c1, 4) / (math.pow(c1, 4) + 1900.0))
        h1 = math.degrees(math.atan2(b1, a1)) + (0 if b1 >= 0 else 360.0)
        t = (
            0.56 + abs(0.2 * math.cos(math.radians(h1 + 168.0)))
            if 164 <= h1 <= 345
            else 0.36 + abs(0.4 * math.cos(math.radians(h1 + 35)))
        )
        sh = sc * (f * t + 1 - f)
        dlw, dcw, dhw = dl / (l * sl), dc / (c * sc), dh / sh
        de = math.sqrt(math.pow(dlw, 2) + math.pow(dcw, 2) + math.pow(dhw, 2))
    elif method in ("00", "2k", "2000", "cie00", "cie2k", "cie2000"):
        pow25_7 = math.pow(25, 7)
        k_l = p1 if isinstance(p1, (float, int)) else 1.0
        k_c = p2 if isinstance(p2, (float, int)) else 1.0
        k_h = p3 if isinstance(p3, (float, int)) else 1.0
        c1 = math.sqrt(math.pow(a1, 2) + math.pow(b1, 2))
        c2 = math.sqrt(math.pow(a2, 2) + math.pow(b2, 2))
        c_avg = avg(c1, c2)
        g = 0.5 * (1 - math.sqrt(math.pow(c_avg, 7) / (math.pow(c_avg, 7) + pow25_7)))
        l1_ = L1
        a1_ = (1 + g) * a1
        b1_ = b1
        l2_ = L2
        a2_ = (1 + g) * a2
        b2_ = b2
        c1_ = math.sqrt(math.pow(a1_, 2) + math.pow(b1_, 2))
        c2_ = math.sqrt(math.pow(a2_, 2) + math.pow(b2_, 2))
        h1_ = (
            0
            if a1_ == 0 and b1_ == 0
            else math.degrees(math.atan2(b1_, a1_)) + (0 if b1_ >= 0 else 360.0)
        )
        h2_ = (
            0
            if a2_ == 0 and b2_ == 0
            else math.degrees(math.atan2(b2_, a2_)) + (0 if b2_ >= 0 else 360.0)
        )
        dh_cond = 1.0 if h2_ - h1_ > 180 else (2.0 if h2_ - h1_ < -180 else 0)
        dh_ = (
            h2_ - h1_
            if dh_cond == 0
            else (h2_ - h1_ - 360.0 if dh_cond == 1 else h2_ + 360.0 - h1_)
        )
        dl_ = l2_ - l1_
        dl = dl_
        dc_ = c2_ - c1_
        dc = dc_
        dhh_ = 2 * math.sqrt(c1_ * c2_) * math.sin(math.radians(dh_ / 2.0))
        dh = dhh_
        l__avg = avg(l1_, l2_)
        c__avg = avg(c1_, c2_)
        h__avg_cond = (
            3.0
            if c1_ * c2_ == 0
            else (0 if abs(h2_ - h1_) <= 180 else (1.0 if h2_ + h1_ < 360 else 2.0))
        )
        h__avg = (
            h1_ + h2_
            if h__avg_cond == 3
            else (
                avg(h1_, h2_)
                if h__avg_cond == 0
                else (
                    avg(h1_, h2_) + 180.0 if h__avg_cond == 1 else avg(h1_, h2_) - 180.0
                )
            )
        )
        ab = math.pow(l__avg - 50.0, 2)  # (L'_ave-50)^2
        s_l = 1 + 0.015 * ab / math.sqrt(20.0 + ab)
        s_c = 1 + 0.045 * c__avg
        t = (
            1
            - 0.17 * math.cos(math.radians(h__avg - 30.0))
            + 0.24 * math.cos(math.radians(2.0 * h__avg))
            + 0.32 * math.cos(math.radians(3.0 * h__avg + 6.0))
            - 0.2 * math.cos(math.radians(4 * h__avg - 63.0))
        )
        s_h = 1 + 0.015 * c__avg * t
        dtheta = 30.0 * math.exp(-1 * math.pow((h__avg - 275.0) / 25.0, 2))
        r_c = 2.0 * math.sqrt(math.pow(c__avg, 7) / (math.pow(c__avg, 7) + pow25_7))
        r_t = -math.sin(math.radians(2.0 * dtheta)) * r_c
        aj = dl_ / s_l / k_l  # dL' / k_L / S_L
        ak = dc_ / s_c / k_c  # dC' / k_C / S_C
        al = dhh_ / s_h / k_h  # dH' / k_H / S_H
        dlw, dcw, dhw = aj, ak, al
        de = math.sqrt(
            math.pow(aj, 2) + math.pow(ak, 2) + math.pow(al, 2) + r_t * ak * al
        )
    else:
        # dE 1976
        dl = L2 - L1
        c1 = math.sqrt(math.pow(a1, 2) + math.pow(b1, 2))
        c2 = math.sqrt(math.pow(a2, 2) + math.pow(b2, 2))
        dc = c2 - c1
        dh2 = math.pow(a1 - a2, 2) + math.pow(b1 - b2, 2) - math.pow(dc, 2)
        dh = math.sqrt(dh2) if dh2 > 0 else 0
        dlw, dcw, dhw = dl, dc, dh
        de = math.sqrt(math.pow(dl, 2) + math.pow(a1 - a2, 2) + math.pow(b1 - b2, 2))

    return {
        "E": de,
        "L": dl,
        "C": dc,
        "H": dh,
        "a": a1 - a2,
        "b": b1 - b2,
        # Weighted
        "Lw": dlw,
        "Cw": dcw,
        "Hw": dhw,
    }


def CIEDCCT2xyY(T: float, scale: float = 1.0) -> tuple[float, float, float]:  # noqa: N802, N803
    """Convert from CIE correlated daylight temperature to xyY.

    Based on formula from http://brucelindbloom.com/Eqn_T_to_xy.html

    Args:
        T (float): The temperature in Kelvin.
        scale (float): The scale factor. Defaults to 1.0.

    Returns:
        tuple[float, float, float]: The xyY values.
    """
    if isinstance(T, str):
        # Assume standard illuminant, e.g. "D50"
        return XYZ2xyY(*get_standard_illuminant(T, scale=scale))
    if not (2500 <= T <= 25000):
        # Lower limit of 2500 is consistent with Argyll xicc/xspect.c daylight_il
        # Actual usable lower limit lies at roughly 2244
        return None
    if T < 4000:
        # Only accurate down to about 4000
        warnings.warn(
            "Daylight CCT is only accurate down to about 4000 K",
            Warning,
            stacklevel=2,
        )
    if T <= 7000:
        xd = (
            ((-4.607 * math.pow(10, 9)) / math.pow(T, 3))
            + ((2.9678 * math.pow(10, 6)) / math.pow(T, 2))
            + ((0.09911 * math.pow(10, 3)) / T)
            + 0.244063
        )
    else:
        xd = (
            ((-2.0064 * math.pow(10, 9)) / math.pow(T, 3))
            + ((1.9018 * math.pow(10, 6)) / math.pow(T, 2))
            + ((0.24748 * math.pow(10, 3)) / T)
            + 0.237040
        )
    yd = -3 * math.pow(xd, 2) + 2.87 * xd - 0.275
    return xd, yd, scale


def CIEDCCT2XYZ(T: float, scale: float = 1.0) -> tuple[float, float, float]:  # noqa: N802, N803
    """Convert from CIE correlated daylight temperature to XYZ.

    Args:
        T (float): The temperature in Kelvin.
        scale (float): The scale factor. Defaults to 1.0.

    Returns:
        tuple[float, float, float]: The XYZ values.
    """
    xyY = CIEDCCT2xyY(T, scale)  # noqa: N806
    return xyY2XYZ(*xyY) if xyY else None  # noqa: N806


def get_dbl_min() -> float:
    """Get the smallest positive normalized double value.

    Returns:
        float: The smallest positive normalized double value.
    """
    t = "0.0"
    i = 10
    n = 0
    dbl_min = 0.0
    while True:
        if i > 1:
            i -= 1
        else:
            t += "0"
            i = 9
        if float(t + str(i)) == 0.0:
            if n > 1:
                break
            n += 1
            t += str(i)
            i = 10
        else:
            if n > 1:
                n -= 1
            dbl_min = float(t + str(i))
    return dbl_min


DBL_MIN = get_dbl_min()
def LCHab2Lab(L: float, C: float, H: float) -> tuple[float, float, float]:  # noqa: N802, N803
    """Convert from LCHab to Lab.

    Args:
        L (float): The L value of the color.
        C (float): The C value of the color.
        H (float): The H value of the color.

    Returns:
        tuple[float, float, float]: The L, a, b values.
    """
    a = C * math.cos(H * math.pi / 180.0)
    b = C * math.sin(H * math.pi / 180.0)
    return L, a, b


def Lab2LCHab(L: float, a: float, b: float) -> tuple[float, float, float]:  # noqa: N802, N803
    """Convert from Lab to LCHab.

    Args:
        L (float): The L value of the color.
        a (float): The a value of the color.
        b (float): The b value of the color.

    Returns:
        tuple[float, float, float]: The LCHab values.
    """
    c = math.sqrt(math.pow(a, 2) + math.pow(b, 2))
    h = 180.0 * math.atan2(b, a) / math.pi
    if h < 0.0:
        h += 360.0
    return L, c, h


def LinearRGB2ICtCp(  # noqa: N802
    R: float,  # noqa: N803
    G: float,  # noqa: N803
    B: float,  # noqa: N803
    oetf: None | Callable = None,
) -> tuple[float, float, float]:
    """Rec. 2020 linear RGB to non-linear ICtCp.

    http://www.dolby.com/us/en/technologies/dolby-vision/ICtCp-white-paper.pdf
    """
    if oetf is None:

        def oetf(FD: float) -> float:  # noqa: N803
            """Default OETF for Rec. 2020.

            Args:
                FD (float): The value to apply the OETF to.

            Returns:
                float: The transformed value.
            """
            return special_pow(FD, 1.0 / -2084)

    lms = LinearRGB2LMS_matrix * (R, G, B)
    l_, m_, s_ = (oetf(FD) for FD in lms)
    i, ct, cp = L_M_S_2ICtCp_matrix * (l_, m_, s_)
    return i, ct, cp


def XYZ2ICtCp(  # noqa: N802
    X: float,  # noqa: N803
    Y: float,  # noqa: N803
    Z: float,  # noqa: N803
    clamp: bool = False,
    oetf: None | Callable = None,
) -> tuple[float, float, float]:
    """XYZ to ICtCp.

    Args:
        X (float): The X value of the color.
        Y (float): The Y value of the color.
        Z (float): The Z value of the color.
        clamp (bool): If True, clamp the output values to [0, 1].
            Defaults to False.
        oetf (function): The opto-electrical transfer function to use.
            Defaults to the Rec. 2020 OETF.
            This function should take a single argument and return a float.
            The default function is the Rec. 2020 OETF.
            See the `special_pow` function for more details.

    Returns:
        tuple: The ICtCp values.
    """
    if oetf is None:

        def oetf(E: float) -> float:  # noqa: N803
            """Default OETF for Rec. 2020.

            Args:
                E (float): The value to apply the OETF to.

            Returns:
                float: The transformed value.
            """
            return special_pow(E, 1.0 / -2084)

    return LinearRGB2ICtCp(
        *XYZ2RGB(X, Y, Z, "Rec. 2020", clamp=clamp, oetf=lambda v: v), oetf
    )


def rgb_to_xyz_matrix(
    rx: float,
    ry: float,
    gx: float,
    gy: float,
    bx: float,
    by: float,
    whitepoint: None | float | str | list | tuple = None,
    scale: float = 1.0,
) -> Matrix3x3:
    """Create and return an RGB to XYZ matrix.

    Args:
        rx (float): The x coordinate of the red primary.
        ry (float): The y coordinate of the red primary.
        gx (float): The x coordinate of the green primary.
        gy (float): The y coordinate of the green primary.
        bx (float): The x coordinate of the blue primary.
        by (float): The y coordinate of the blue primary.
        whitepoint (None | float | str | list | tuple): The white point
            to use for conversion. If None, the default white point will be
            used.
        scale (float): The scale factor for the XYZ values. Defaults to 1.0.

    Returns:
        Matrix3x3: The RGB to XYZ matrix.
    """
    whitepoint = get_whitepoint(whitepoint, scale)
    Xr, Yr, Zr = xyY2XYZ(rx, ry, scale)  # noqa: N806
    Xg, Yg, Zg = xyY2XYZ(gx, gy, scale)  # noqa: N806
    Xb, Yb, Zb = xyY2XYZ(bx, by, scale)  # noqa: N806
    Sr, Sg, Sb = (  # noqa: N806
        Matrix3x3(((Xr, Xg, Xb), (Yr, Yg, Yb), (Zr, Zg, Zb))).inverted() * whitepoint
    )
    return Matrix3x3(
        (
            (Sr * Xr, Sg * Xg, Sb * Xb),
            (Sr * Yr, Sg * Yg, Sb * Yb),
            (Sr * Zr, Sg * Zg, Sb * Zb),
        )
    )


@cache
def get_rgb_space(
    rgb_space: None | str | list | tuple = None, scale: float = 1.0
) -> tuple[float,]:
    """Return gamma, whitepoint, primaries and RGB -> XYZ matrix.

    Args:
        rgb_space (None | str | list | tuple): The RGB space
            to use for conversion. Defaults to sRGB if not set.
            If a string is given, it must be a valid RGB space name.
            If a list or tuple is given, it must be in the format
            (gamma, whitepoint, red, green, blue).
            The whitepoint can be a string (e.g. "D50"), a tuple of XYZ
            coordinates, or a color temperature in degrees K (float or int).
            The gamma should be a float. The RGB primaries red, green,
            blue should be lists or tuples of xyY coordinates (only x and
            y will be used, so Y can be zero or None).
        scale (float): Scale factor for the XYZ values. Defaults to 1.0.

    Returns:
        tuple: A tuple containing the gamma, whitepoint, red, green, blue
            primaries in xyY format, and the RGB to XYZ matrix.
    """
    if not rgb_space:
        rgb_space = "sRGB"
    if isinstance(rgb_space, str):
        rgb_space = rgb_spaces[rgb_space]
    gamma = rgb_space[0] or rgb_spaces["sRGB"][0]
    whitepoint = get_whitepoint(rgb_space[1] or rgb_spaces["sRGB"][1], scale)
    rx, ry, rY = rxyY = rgb_space[2] or rgb_spaces["sRGB"][2]  # noqa: N806
    gx, gy, gY = gxyY = rgb_space[3] or rgb_spaces["sRGB"][3]  # noqa: N806
    bx, by, bY = bxyY = rgb_space[4] or rgb_spaces["sRGB"][4]  # noqa: N806
    matrix = rgb_to_xyz_matrix(rx, ry, gx, gy, bx, by, whitepoint, scale)
    return gamma, whitepoint, rxyY, gxyY, bxyY, matrix


@cache
def get_standard_illuminant(
    illuminant_name: str = "D50",
    priority: tuple = (
        "ISO 11664-2:2007",
        "ICC",
        "ASTM E308-01",
        "Wyszecki & Stiles",
        None,
    ),
    scale: float = 1.0,
) -> tuple[float, float, float]:
    """Return a standard illuminant as XYZ coordinates.

    Args:
        illuminant_name (str): The name of the standard illuminant to return.
            Defaults to "D50".
        priority (tuple): A tuple of standard names to search for the
            illuminant. The first one found will be returned.
            Defaults to ("ISO 11664-2:2007", "ICC", "ASTM E308-01",
            "Wyszecki & Stiles", None).
        scale (float): Scale factor for the XYZ values. Defaults to 1.0.

    Raises:
        ValueError: If the illuminant name is not recognized or if no
            illuminant is found in the given priority list.

    Returns:
        tuple[float, float, float]: A tuple of XYZ coordinates scaled by the
            given scale factor.
    """
    illuminant = None
    for standard_name in priority:
        if standard_name not in standard_illuminants:
            raise ValueError(f'Unrecognized standard "{standard_name}"')
        illuminant = standard_illuminants.get(standard_name).get(
            illuminant_name.upper(), None
        )
        if illuminant:
            return illuminant["X"] * scale, 1.0 * scale, illuminant["Z"] * scale
    raise ValueError(f'Unrecognized illuminant "{illuminant_name}"')


@overload
def get_whitepoint(
    whitepoint: list,
    scale: float = 1.0,
    planckian: bool = False,
) -> list[float]: ...


@overload
def get_whitepoint(
    whitepoint: None | float | str | tuple,
    scale: float = 1.0,
    planckian: bool = False,
) -> tuple[float, float, float]: ...


@cache
def get_whitepoint(
    whitepoint: None | float | str | list | tuple = None,
    scale: float = 1.0,
    planckian: bool = False,
) -> tuple[float, float, float]:
    """Return a whitepoint as XYZ coordinates.

    Args:
        whitepoint: A string (e.g. "D50"), a tuple of XYZ coordinates, or a
            color temperature in degrees K (float or int). Defaults to D50 if
            not set.
        scale: Scale factor for the XYZ values. Defaults to 1.0.
        planckian: If True, interpret the whitepoint as a Planckian color
            temperature. Defaults to False.

    Returns:
        tuple: A tuple of XYZ coordinates scaled by the given scale factor.
    """
    if isinstance(whitepoint, (list, tuple)):
        return whitepoint
    if not whitepoint:
        whitepoint = "D50"
    if isinstance(whitepoint, str):
        whitepoint = get_standard_illuminant(whitepoint)
    elif isinstance(whitepoint, (float, int)):
        cct = whitepoint
        if planckian:
            whitepoint = planckianCT2XYZ(cct)
            if not whitepoint:
                raise ValueError(
                    f"Planckian color temperature {cct} out of range (1667, 25000)"
                )
        else:
            whitepoint = CIEDCCT2XYZ(cct)
            if not whitepoint:
                raise ValueError(
                    f"Daylight color temperature {cct} out of range (2500, 25000)"
                )
    if scale > 1.0 and whitepoint[1] == 100:
        scale = 1.0
    return tuple(v * scale for v in whitepoint)


def planckianCT2XYZ(T: float, scale: float = 1.0) -> None | tuple[float, float, float]:  # noqa: N802, N803
    """Convert from planckian temperature to XYZ.

    T = temperature in Kelvin.

    Args:
        T (float): Temperature in Kelvin.
        scale (float): Scale factor for the XYZ values.
            Defaults to 1.0.

    Returns:
        None | tuple[float, float, float]: A tuple of XYZ coordinates (X, Y, Z)
            if xyY is not None, None otherwise.
    """
    xyY = planckianCT2xyY(T, scale)  # noqa: N806
    return xyY2XYZ(*xyY) if xyY else None


def planckianCT2xyY(T: float, scale: float = 1.0) -> tuple[float, float, float]:  # noqa: N802, N803
    """Convert from planckian temperature to xyY.

    T = temperature in Kelvin.

    Formula from http://en.wikipedia.org/wiki/Planckian_locus

    Args:
        T (float): Temperature in Kelvin.
        scale (float, optional): Scale factor for the xyY values.
            Defaults to 1.0.

    Returns:
        tuple[float, float, float]: A tuple of xyY coordinates (x, y, Y).
    """
    if 1667 <= T <= 4000:
        x = (
            -0.2661239 * (math.pow(10, 9) / math.pow(T, 3))
            - 0.2343580 * (math.pow(10, 6) / math.pow(T, 2))
            + 0.8776956 * (math.pow(10, 3) / T)
            + 0.179910
        )
    elif 4000 <= T <= 25000:
        x = (
            -3.0258469 * (math.pow(10, 9) / math.pow(T, 3))
            + 2.1070379 * (math.pow(10, 6) / math.pow(T, 2))
            + 0.2226347 * (math.pow(10, 3) / T)
            + 0.24039
        )
    else:
        return None
    if 1667 <= T <= 2222:
        y = (
            -1.1063814 * math.pow(x, 3)
            - 1.34811020 * math.pow(x, 2)
            + 2.18555832 * x
            - 0.20219683
        )
    elif 2222 <= T <= 4000:
        y = (
            -0.9549476 * math.pow(x, 3)
            - 1.37418593 * math.pow(x, 2)
            + 2.09137015 * x
            - 0.16748867
        )
    elif 4000 <= T <= 25000:
        y = (
            3.0817580 * math.pow(x, 3)
            - 5.87338670 * math.pow(x, 2)
            + 3.75112997 * x
            - 0.37001483
        )
    return x, y, scale


def xyY2CCT(x: float, y: float, Y: float = 1.0) -> None | float:  # noqa: N802, N803
    """Convert from xyY to correlated color temperature.

    Args:
        x (float): x coordinate in xyY color space.
        y (float): y coordinate in xyY color space.
        Y (float, optional): Y coordinate in xyY color space.

    Returns:
        None | float: Correlated color temperature in Kelvin.
    """
    return XYZ2CCT(*xyY2XYZ(x, y, Y))


def xyY2Lab(  # noqa: N802
    x: float,
    y: float,
    Y: float = 1.0,  # noqa: N803
    whitepoint: None | float | str | tuple | list = None,
) -> tuple[float, float, float]:
    """Convert from xyY to Lab color space.

    Args:
        x (float): x coordinate in xyY color space.
        y (float): y coordinate in xyY color space.
        Y (float, optional): Y coordinate in xyY color space.
        whitepoint ( None | float | str | tuple | list): Whitepoint to
            use for conversion. Defaults to D50 if not set.

    Returns:
        tuple[float, float, float]: A tuple of Lab coordinates (L, a, b).
    """
    return XYZ2Lab(*xyY2XYZ(x, y, Y), whitepoint)


def xyY2XYZ(x: float, y: float, Y: float = 1.0) -> tuple[float, float, float]:  # noqa: N802, N803
    """Convert from xyY to XYZ.

    Based on formula from http://brucelindbloom.com/Eqn_xyY_to_XYZ.html

    Implementation Notes:
    1. Watch out for the case where y = 0. In that case, X = Y = Z = 0 is
       returned.
    2. The output XYZ values are in the nominal range [0.0, Y[xyY]].

    Args:
        x (float): x coordinate in xyY color space.
        y (float): y coordinate in xyY color space.
        Y (float, optional): Y coordinate in xyY color space. The default is 1.0.

    Returns:
        tuple[float, float, float]: A tuple of XYZ coordinates (X, Y, Z).
    """
    if y == 0:
        return 0, 0, 0
    return (float(x * Y) / y), Y, (float((1 - x - y) * Y) / y)


def LERP(a: float, b: float, c: float) -> float:  # noqa: N802
    """Linear interpolation macro.

    Is 'a' when c == 0.0 and 'b' when c == 1.0

    Args:
        a (float): Start value.
        b (float): End value.
        c (float): Interpolation factor (0.0 to 1.0).

    Returns:
        float: Interpolated value.
    """
    return (b - a) * c + a


def XYZ2CCT(X: float, Y: float, Z: float) -> None | float:  # noqa: N802, N803
    """Convert from XYZ to correlated color temperature.

    Derived from ANSI C implementation by Bruce Lindbloom
    http://brucelindbloom.com/Eqn_XYZ_to_T.html

    Return: correlated color temperature if successful, else None.

    Description:
    This is an implementation of Robertson's method of computing the
    correlated color temperature of an XYZ color. It can compute correlated
    color temperatures in the range [1666.7K, infinity].

    Reference:
    "Color Science: Concepts and Methods, Quantitative Data and Formulae",
    Second Edition, Gunter Wyszecki and W. S. Stiles, John Wiley & Sons,
    1982, pp. 227, 228.


    Args:
        X (float): X coordinate in XYZ color space.
        Y (float): Y coordinate in XYZ color space.
        Z (float): Z coordinate in XYZ color space.

    Returns:
        None | float: Correlated color temperature in Kelvin if successful,
            else None.
    """
    rt = [  # reciprocal temperature (K)
        DBL_MIN,
        10.0e-6,
        20.0e-6,
        30.0e-6,
        40.0e-6,
        50.0e-6,
        60.0e-6,
        70.0e-6,
        80.0e-6,
        90.0e-6,
        100.0e-6,
        125.0e-6,
        150.0e-6,
        175.0e-6,
        200.0e-6,
        225.0e-6,
        250.0e-6,
        275.0e-6,
        300.0e-6,
        325.0e-6,
        350.0e-6,
        375.0e-6,
        400.0e-6,
        425.0e-6,
        450.0e-6,
        475.0e-6,
        500.0e-6,
        525.0e-6,
        550.0e-6,
        575.0e-6,
        600.0e-6,
    ]
    uvt = [
        [0.18006, 0.26352, -0.24341],
        [0.18066, 0.26589, -0.25479],
        [0.18133, 0.26846, -0.26876],
        [0.18208, 0.27119, -0.28539],
        [0.18293, 0.27407, -0.30470],
        [0.18388, 0.27709, -0.32675],
        [0.18494, 0.28021, -0.35156],
        [0.18611, 0.28342, -0.37915],
        [0.18740, 0.28668, -0.40955],
        [0.18880, 0.28997, -0.44278],
        [0.19032, 0.29326, -0.47888],
        [0.19462, 0.30141, -0.58204],
        [0.19962, 0.30921, -0.70471],
        [0.20525, 0.31647, -0.84901],
        [0.21142, 0.32312, -1.0182],
        [0.21807, 0.32909, -1.2168],
        [0.22511, 0.33439, -1.4512],
        [0.23247, 0.33904, -1.7298],
        [0.24010, 0.34308, -2.0637],
        [0.24792, 0.34655, -2.4681],  # Note: 0.24792 is a corrected value
        # for the error found in W&S as 0.24702
        [0.25591, 0.34951, -2.9641],
        [0.26400, 0.35200, -3.5814],
        [0.27218, 0.35407, -4.3633],
        [0.28039, 0.35577, -5.3762],
        [0.28863, 0.35714, -6.7262],
        [0.29685, 0.35823, -8.5955],
        [0.30505, 0.35907, -11.324],
        [0.31320, 0.35968, -15.628],
        [0.32129, 0.36011, -23.325],
        [0.32931, 0.36038, -40.770],
        [0.33724, 0.36051, -116.45],
    ]
    if (X < 1.0e-20 and Y < 1.0e-20 and Z < 1.0e-20) or X + 15.0 * Y + 3.0 * Z == 0:
        return None  # protect against possible divide-by-zero failure
    us = (4.0 * X) / (X + 15.0 * Y + 3.0 * Z)
    vs = (6.0 * Y) / (X + 15.0 * Y + 3.0 * Z)
    dm = 0.0
    i = 0
    while i < 31:
        di = (vs - uvt[i][1]) - uvt[i][2] * (us - uvt[i][0])
        if i > 0 and ((di < 0.0 <= dm) or (di >= 0.0 > dm)):
            break  # found lines bounding (us, vs) : i-1 and i
        dm = di
        i += 1
    if i == 31:
        # bad XYZ input, color temp would be less than minimum of 1666.7
        # degrees, or too far towards blue
        return None
    di = di / math.sqrt(1.0 + uvt[i][2] * uvt[i][2])
    dm = dm / math.sqrt(1.0 + uvt[i - 1][2] * uvt[i - 1][2])
    p = dm / (dm - di)  # p = interpolation parameter, 0.0 : i-1, 1.0 : i
    p = 1.0 / (LERP(rt[i - 1], rt[i], p))
    return p  # noqa: RET504


def XYZ2Lab(  # noqa: N802
    X: float,  # noqa: N803
    Y: float,  # noqa: N803
    Z: float,  # noqa: N803
    whitepoint: None | float | str | tuple | list = None,
    scale: float = 100,
) -> tuple[float, float, float]:
    """Convert from XYZ to Lab.

    The input Y value needs to be in the nominal range [0.0, scale] and
    other input values scaled accordingly.
    The output L value is in the nominal range [0.0, 100.0].

    whitepoint can be string (e.g. "D50"), a tuple of XYZ coordinates or
    color temperature as float or int. Defaults to D50 if not set.

    Based on formula from http://brucelindbloom.com/Eqn_XYZ_to_Lab.html

    Args:
        X (float): X value.
        Y (float): Y value.
        Z (float): Z value.
        whitepoint (None | float | str | tuple | list): Whitepoint.
            Defaults to D50.
        scale (float): Scale factor. Defaults to 100.

    Returns:
        tuple[float, float, float]: L, a, b values.
    """
    Xr, Yr, Zr = get_whitepoint(whitepoint, scale)  # noqa: N806

    xr = X / Xr
    yr = Y / Yr
    zr = Z / Zr
    fx = cbrt(xr) if xr > LSTAR_E else (LSTAR_K * xr + 16) / 116.0
    fy = cbrt(yr) if yr > LSTAR_E else (LSTAR_K * yr + 16) / 116.0
    fz = cbrt(zr) if zr > LSTAR_E else (LSTAR_K * zr + 16) / 116.0
    l = 116 * fy - 16
    a = 500 * (fx - fy)
    b = 200 * (fy - fz)

    return l, a, b


def XYZ2RGB(  # noqa: N802
    X: float,  # noqa: N803
    Y: float,  # noqa: N803
    Z: float,  # noqa: N803
    rgb_space: None | str | list | tuple = None,
    scale: float = 1.0,
    round_: bool = False,
    clamp: bool = True,
    oetf: None | Callable = None,
) -> list[float]:
    """Convert from XYZ to RGB.

    Use optional RGB colorspace definition, which can be a named colorspace
    (e.g. "CIE RGB") or must be a tuple in the following format:

    (gamma, whitepoint, red, green, blue)

    whitepoint can be a string (e.g. "D50"), a tuple of XYZ coordinates,
    or a color temperatur in degrees K (float or int). Gamma should be a float.
    The RGB primaries red, green, blue should be lists or tuples of xyY
    coordinates (only x and y will be used, so Y can be zero or None).

    If no colorspace is given, it defaults to sRGB.

    Based on formula from http://brucelindbloom.com/Eqn_XYZ_to_RGB.html

    Implementation Notes:
    1. The transformation matrix [M] is calculated from the RGB reference
       primaries as discussed here:
       http://brucelindbloom.com/Eqn_RGB_XYZ_Matrix.html
    2. gamma is the gamma value of the RGB color system used. Many common ones
       may be found here:
       http://brucelindbloom.com/WorkingSpaceInfo.html#Specifications
    3. The output RGB values are in the nominal range [0.0, scale].
    4. If the input XYZ color is not relative to the same reference white as
       the RGB system, you must first apply a chromatic adaptation transform
       [http://brucelindbloom.com/Eqn_ChromAdapt.html] to the XYZ color to
       convert it from its own reference white to the reference white of the
       RGB system.
    5. Sometimes the more complicated special case of sRGB shown above is
       replaced by a "simplified" version using a straight gamma function with
       gamma = 2.2.

    Args:
        X (float): X value.
        Y (float): Y value.
        Z (float): Z value.
        rgb_space (None | str | list | tuple): RGB colorspace definition.
            Defaults to sRGB.
        scale (float): Scale factor for RGB output. Defaults to 1.0.
        round_ (int | bool): Number of decimal places to round the output to.
            If False, no rounding is applied. Defaults to False.
        clamp (bool): If True, clamps the RGB values to the range [0.0, 1.0].
            Defaults to True.
        oetf (None | callable): Optional opto-electronic transfer function
            to apply to the RGB values. If None, no OETF is applied.
            Defaults to None.

    Returns:
        list[float]: RGB values in the range [0.0, scale].
    """
    trc, _whitepoint, _rxyY, _gxyY, _bxyY, matrix = get_rgb_space(rgb_space)  # noqa: N806
    rgb = matrix.inverted() * [X, Y, Z]
    is_trc = isinstance(trc, (list, tuple))
    for i, v in enumerate(rgb):
        gamma = trc[i] if is_trc else trc
        if clamp:
            v = min(1.0, max(0.0, v))
        if oetf:
            rgb[i] = oetf(v)
        elif isinstance(gamma, (list, tuple)):
            key = id(gamma)
            if key not in XYZ2RGB.interp:
                ginterp = Interp(
                    gamma,
                    [n / float(len(gamma) - 1) for n in range(len(gamma))],
                    use_numpy=True,
                )
                XYZ2RGB.interp[key] = ginterp
            else:
                ginterp = XYZ2RGB.interp[key]
            rgb[i] = ginterp(v)
        else:
            rgb[i] = special_pow(v, 1.0 / gamma)
        rgb[i] *= scale
        if round_ is not False:
            rgb[i] = round(rgb[i], round_)
    return rgb


XYZ2RGB.interp = {}
def XYZ2xyY(  # noqa: N802
    X: float,  # noqa: N803
    Y: float,  # noqa: N803
    Z: float,  # noqa: N803
    whitepoint: None | float | str | tuple | list = None,
) -> tuple[float, float, float]:
    """Convert from XYZ to xyY.

    Based on formula from http://brucelindbloom.com/Eqn_XYZ_to_xyY.html

    Implementation Notes:
    1. Watch out for black, where X = Y = Z = 0. In that case, x and y are set
       to the chromaticity coordinates of the reference whitepoint.
    2. The output Y value is in the nominal range [0.0, Y[XYZ]].

    Args:
        X (float): X value.
        Y (float): Y value.
        Z (float): Z value.
        whitepoint (None | float | str | tuple | list): Whitepoint.
            Defaults to D50.

    Returns:
        tuple[float, float, float]: x, y, Y values.
    """
    if X + Y + Z == 0:
        # We can't check for X == Y == Z == 0 because they may actually add up
        # to 0, thus resulting in ZeroDivisionError later
        x, y, Y = XYZ2xyY(*get_whitepoint(whitepoint))  # noqa: N806
        return x, y, 0.0
    x = X / float(X + Y + Z)
    y = Y / float(X + Y + Z)
    return x, y, Y


def xy_CCT_delta(  # noqa: N802
    x: float, y: float, daylight: bool = True, method: int = 2000
) -> tuple[float, float]:
    """Return CCT and delta to locus.

    Args:
        x (float):  x chromaticity coordinate
        y (float):  y chromaticity coordinate
        daylight (bool):  True for daylight locus, False for planckian locus
        method (int):  Method to use for delta calculation

    Returns:
        tuple[float, float]:  CCT and delta to locus.
    """
    cct = xyY2CCT(x, y)
    d = None
    if cct:
        locus = None
        if daylight:
            # Daylight locus
            if 2500 <= cct <= 25000:
                locus = CIEDCCT2XYZ(cct, 100.0)
        # Planckian locus
        elif 1667 <= cct <= 25000:
            locus = planckianCT2XYZ(cct, 100.0)
        if locus:
            l2, a2, b2 = xyY2Lab(x, y, 100.0, locus)
            d = delta(l2, 0, 0, l2, a2, b2, method)
    return cct, d


class Interp:
    """Interpolation class.

    Args:
        xp (list): x values for interpolation.
        fp (list): f(x) values for interpolation.
        left (float, optional): Value to return for x < min(xp). Defaults to
            None.
        right (float, optional): Value to return for x > max(xp). Defaults to
            None.
        use_numpy (bool, optional): Use numpy for speed. Defaults to False.
    """

    def __init__(
        self,
        xp: list[float],
        fp: list[float],
        left: None | float = None,
        right: None | float = None,
        use_numpy: bool = False,
    ) -> None:
        if use_numpy:
            # Use numpy for speed
            xp = numpy.array(xp)
            fp = numpy.array(fp)
        self.xp = xp
        self.fp = fp
        self.left = left
        self.right = right
        self.lookup = {}
        self.use_numpy = use_numpy

    def __call__(self, x: float) -> float:
        """Return the interpolated value for x.

        Args:
            x (float): The x value to interpolate.

        Returns:
            float: The interpolated value at x.
        """
        if x not in self.lookup:
            self.lookup[x] = self._interp(x)
        return self.lookup[x]

    def _interp(self, x: float) -> float:
        """Perform the interpolation.

        Args:
            x (float): The x value to interpolate.

        Returns:
            float: The interpolated value at x.
        """
        if self.use_numpy:
            return numpy.interp(x, self.xp, self.fp, self.left, self.right)
        return interp(x, self.xp, self.fp, self.left, self.right)


class Matrix3x3(list):
    """Simple 3x3 matrix.

    Args:
        matrix (list tuple, optional): A 3x3 matrix to initialize with.
            Defaults to None.
    """

    def __init__(self, matrix: None | list | tuple = None) -> None:
        super().__init__()
        self._reset()

        # TODO: Matrix should initialize to identity matrix if None or empty.
        # if matrix is None or (isinstance(matrix, (list, tuple)) and len(matrix) == 0):
        #     matrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]

        if matrix:
            self.update(matrix)

    def update(self, matrix: list | tuple) -> None:
        """Update the matrix with a new 3x3 matrix.

        Args:
            matrix (list | tuple): A 3x3 matrix to update with.

        Raises:
            ValueError: If the matrix is not 3x3.
            ValueError: If the rows or columns of the matrix are not of length 3.
        """
        if len(matrix) != 3:
            raise ValueError(f"Invalid number of rows for 3x3 matrix: {len(matrix)}")
        self._reset()
        while len(self):
            self.pop()
        for row in matrix:
            if len(row) != 3:
                raise ValueError(
                    f"Invalid number of columns for 3x3 matrix: {len(row)}"
                )
            self.append([])
            for column in row:
                self[-1].append(column)

    def _reset(self) -> None:
        self._inverted = None
        self._transposed = None
        self._rounded = {}
        self._applied = {}

    def __add__(self, matrix: list | tuple | Matrix3x3) -> Matrix3x3:
        """Matrix addition.

        Args:
            matrix (Matrix3x3 or list or tuple): The matrix to add.

        Returns:
            Matrix3x3: The result of the addition.
        """
        instance = self.__class__()
        instance.update(
            [
                [
                    self[0][0] + matrix[0][0],
                    self[0][1] + matrix[0][1],
                    self[0][2] + matrix[0][2],
                ],
                [
                    self[1][0] + matrix[1][0],
                    self[1][1] + matrix[1][1],
                    self[1][2] + matrix[1][2],
                ],
                [
                    self[2][0] + matrix[2][0],
                    self[2][1] + matrix[2][1],
                    self[2][2] + matrix[2][2],
                ],
            ]
        )
        return instance

    def __iadd__(self, matrix: list | tuple | Matrix3x3) -> Self:
        """Matrix addition in place."""
        # inplace
        self.update(self.__add__(matrix))
        return self

    @overload
    def __imul__(
        self, matrix: list[float, float, float]
    ) -> list[float, float, float]: ...

    @overload
    def __imul__(
        self, matrix: tuple[float, float, float]
    ) -> list[float, float, float]: ...

    @overload
    def __imul__(self, matrix: Matrix3x3) -> Self: ...

    def __imul__(self, matrix) -> Self:
        """Matrix multiplication.

        Args:
            matrix (Matrix3x3 or list or tuple): The matrix to multiply with.
        """
        # inplace
        self.update(self.__mul__(matrix))
        return self

    @overload
    def __mul__(
        self, matrix: list[float, float, float]
    ) -> list[float, float, float]: ...

    @overload
    def __mul__(
        self, matrix: tuple[float, float, float]
    ) -> list[float, float, float]: ...

    @overload
    def __mul__(self, matrix: Matrix3x3) -> Matrix3x3: ...

    def __mul__(self, matrix):
        """Matrix multiplication.

        Args:
            matrix (Matrix3x3 or list or tuple): The matrix to multiply with.
        """
        if not isinstance(matrix[0], (list, tuple)):
            return [
                self[0][0] * matrix[0]
                + self[0][1] * matrix[1]
                + self[0][2] * matrix[2],
                self[1][0] * matrix[0]
                + self[1][1] * matrix[1]
                + self[1][2] * matrix[2],
                self[2][0] * matrix[0]
                + self[2][1] * matrix[1]
                + self[2][2] * matrix[2],
            ]
        instance = self.__class__()
        instance.update(
            [
                [
                    self[0][0] * matrix[0][0]
                    + self[0][1] * matrix[1][0]
                    + self[0][2] * matrix[2][0],
                    self[0][0] * matrix[0][1]
                    + self[0][1] * matrix[1][1]
                    + self[0][2] * matrix[2][1],
                    self[0][0] * matrix[0][2]
                    + self[0][1] * matrix[1][2]
                    + self[0][2] * matrix[2][2],
                ],
                [
                    self[1][0] * matrix[0][0]
                    + self[1][1] * matrix[1][0]
                    + self[1][2] * matrix[2][0],
                    self[1][0] * matrix[0][1]
                    + self[1][1] * matrix[1][1]
                    + self[1][2] * matrix[2][1],
                    self[1][0] * matrix[0][2]
                    + self[1][1] * matrix[1][2]
                    + self[1][2] * matrix[2][2],
                ],
                [
                    self[2][0] * matrix[0][0]
                    + self[2][1] * matrix[1][0]
                    + self[2][2] * matrix[2][0],
                    self[2][0] * matrix[0][1]
                    + self[2][1] * matrix[1][1]
                    + self[2][2] * matrix[2][1],
                    self[2][0] * matrix[0][2]
                    + self[2][1] * matrix[1][2]
                    + self[2][2] * matrix[2][2],
                ],
            ]
        )
        return instance

    def adjoint(self) -> Matrix3x3:
        """Return adjoint matrix.

        Returns:
            Matrix3x3: Adjoint matrix.
        """
        return self.cofactors().transposed()

    def applied(self, fn: Callable) -> Matrix3x3:
        """Apply function to every element, return new matrix.

        Args:
            fn (callable): Function to apply to each element of the matrix.

        Returns:
            Matrix3x3: A new Matrix3x3 with the function applied to each element.
        """
        if fn in self._applied:
            return self._applied[fn]
        matrix = self.__class__()
        for row in self:
            matrix.append([])
            for column in row:
                matrix[-1].append(fn(column))
        self._applied[fn] = matrix
        return matrix

    def cofactors(self) -> Matrix3x3:
        """Return cofactor matrix.

        Returns:
            Matrix3x3: Cofactor matrix.
        """
        instance = self.__class__()
        instance.update(
            [
                [
                    (self[1][1] * self[2][2] - self[1][2] * self[2][1]),
                    -1 * (self[1][0] * self[2][2] - self[1][2] * self[2][0]),
                    (self[1][0] * self[2][1] - self[1][1] * self[2][0]),
                ],
                [
                    -1 * (self[0][1] * self[2][2] - self[0][2] * self[2][1]),
                    (self[0][0] * self[2][2] - self[0][2] * self[2][0]),
                    -1 * (self[0][0] * self[2][1] - self[0][1] * self[2][0]),
                ],
                [
                    (self[0][1] * self[1][2] - self[0][2] * self[1][1]),
                    -1 * (self[0][0] * self[1][2] - self[1][0] * self[0][2]),
                    (self[0][0] * self[1][1] - self[0][1] * self[1][0]),
                ],
            ]
        )
        return instance

    def determinant(self) -> float:
        """Return determinant of the matrix.

        Returns:
            float: Determinant of the matrix.
        """
        return (
            self[0][0] * self[1][1] * self[2][2]
            + self[1][0] * self[2][1] * self[0][2]
            + self[0][1] * self[1][2] * self[2][0]
        ) - (
            self[2][0] * self[1][1] * self[0][2]
            + self[1][0] * self[0][1] * self[2][2]
            + self[2][1] * self[1][2] * self[0][0]
        )

    def invert(self) -> None:
        """Invert the matrix in place."""
        # inplace
        self.update(self.inverted())

    def inverted(self) -> Matrix3x3:
        """Return inverted matrix.

        Returns:
            Matrix3x3: Inverted matrix.
        """
        if self._inverted:
            return self._inverted
        determinant = self.determinant()
        matrix = self.adjoint()
        instance = self.__class__()
        instance.update(
            [
                [
                    matrix[0][0] / determinant,
                    matrix[0][1] / determinant,
                    matrix[0][2] / determinant,
                ],
                [
                    matrix[1][0] / determinant,
                    matrix[1][1] / determinant,
                    matrix[1][2] / determinant,
                ],
                [
                    matrix[2][0] / determinant,
                    matrix[2][1] / determinant,
                    matrix[2][2] / determinant,
                ],
            ]
        )
        self._inverted = instance
        return instance

    def rounded(self, digits: int = 3) -> Matrix3x3:
        """Round each element of the matrix to the specified number of digits.

        Args:
            digits (int): Number of digits to round to. Default is 3.

        Returns:
            Matrix3x3: A new Matrix3x3 with each element rounded to the
                specified number of digits.
        """
        if digits in self._rounded:
            return self._rounded[digits]
        matrix = self.__class__()
        for row in self:
            matrix.append([])
            for column in row:
                matrix[-1].append(round(column, digits))
        self._rounded[digits] = matrix
        return matrix

    def transpose(self) -> None:
        """Transpose the matrix in place."""
        self.update(self.transposed())

    def transposed(self) -> Matrix3x3:
        """Return transposed matrix.

        Returns:
            Matrix3x3: Transposed matrix.
        """
        if self._transposed:
            return self._transposed
        instance = self.__class__()
        instance.update(
            [
                [self[0][0], self[1][0], self[2][0]],
                [self[0][1], self[1][1], self[2][1]],
                [self[0][2], self[1][2], self[2][2]],
            ]
        )
        self._transposed = instance
        return instance

    def __hash__(self) -> int:
        """Make the Matrix3x3 hashable."""
        return hash(
            f"{self[0][0]},{self[1][0]},{self[2][0]},"
            f"{self[0][1]},{self[1][1]},{self[2][1]},"
            f"{self[0][2]},{self[1][2]},{self[2][2]}"
        )

    def __eq__(self, other: list | tuple | Matrix3x3) -> bool:
        """Check if two matrices are equal.

        Args:
            other (Matrix3x3): The other matrix to compare with.

        Returns:
            bool: True if the matrices are equal, False otherwise.
        """
        if not isinstance(other, (list, tuple, Matrix3x3)):
            return False
        return (
            self[0][0] == other[0][0]
            and self[0][1] == other[0][1]
            and self[0][2] == other[0][2]
            and self[1][0] == other[1][0]
            and self[1][1] == other[1][1]
            and self[1][2] == other[1][2]
            and self[2][0] == other[2][0]
            and self[2][1] == other[2][1]
            and self[2][2] == other[2][2]
        )


LinearRGB2LMS_matrix = Matrix3x3(
    [
        [1688 / 4096.0, 2146 / 4096.0, 262 / 4096.0],
        [683 / 4096.0, 2951 / 4096.0, 462 / 4096.0],
        [99 / 4096.0, 309 / 4096.0, 3688 / 4096.0],
    ]
)
L_M_S_2ICtCp_matrix = Matrix3x3(
    [
        [0.5, 0.5, 0],
        [6610 / 4096.0, -13613 / 4096.0, 7003 / 4096.0],
        [17933 / 4096.0, -17390 / 4096.0, -543 / 4096.0],
    ]
)
standard_illuminants = {
    # 1st level is the standard name => illuminant definitions
    # 2nd level is the illuminant name => CIE XYZ coordinates
    # (Y should always assumed to be 1.0 and is not explicitly defined)
    None: {"E": {"X": 1.00000, "Z": 1.00000}},
    "ASTM E308-01": {
        "A": {"X": 1.09850, "Z": 0.35585},
        "C": {"X": 0.98074, "Z": 1.18232},
        "D50": {"X": 0.96422, "Z": 0.82521},
        "D55": {"X": 0.95682, "Z": 0.92149},
        "D65": {"X": 0.95047, "Z": 1.08883},
        "D75": {"X": 0.94972, "Z": 1.22638},
        "F2": {"X": 0.99186, "Z": 0.67393},
        "F7": {"X": 0.95041, "Z": 1.08747},
        "F11": {"X": 1.00962, "Z": 0.64350},
    },
    "ICC": {"D50": {"X": 0.9642, "Z": 0.8249}, "D65": {"X": 0.9505, "Z": 1.0890}},
    "ISO 11664-2:2007": {
        "D65": {"X": xyY2XYZ(0.3127, 0.329)[0], "Z": xyY2XYZ(0.3127, 0.329)[2]}
    },
    "Wyszecki & Stiles": {
        "A": {"X": 1.09828, "Z": 0.35547},
        "B": {"X": 0.99072, "Z": 0.85223},
        "C": {"X": 0.98041, "Z": 1.18103},
        "D55": {"X": 0.95642, "Z": 0.92085},
        "D65": {"X": 0.95017, "Z": 1.08813},
        "D75": {"X": 0.94939, "Z": 1.22558},
    },
}
