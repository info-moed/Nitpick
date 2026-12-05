"""Patch sets: grayscale, colors, ColorChecker, saturation sweeps, RGB cube; HDR variants."""
from __future__ import annotations

import numpy as np

from . import colormath as cm
from .targets import COLOR_VECS, Patch, Target, color, gray, quantize

# ColorChecker Classic, commonly published approximate sRGB (8-bit) values.
COLORCHECKER = [
    ("Dark skin", (115, 82, 68)), ("Light skin", (194, 150, 130)), ("Blue sky", (98, 122, 157)),
    ("Foliage", (87, 108, 67)), ("Blue flower", (133, 128, 177)), ("Bluish green", (103, 189, 170)),
    ("Orange", (214, 126, 44)), ("Purplish blue", (80, 91, 166)), ("Moderate red", (193, 90, 99)),
    ("Purple", (94, 60, 108)), ("Yellow green", (157, 188, 64)), ("Orange yellow", (224, 163, 46)),
    ("Blue", (56, 61, 150)), ("Green", (70, 148, 73)), ("Red", (175, 54, 60)),
    ("Yellow", (231, 199, 31)), ("Magenta", (187, 86, 149)), ("Cyan", (8, 133, 161)),
    ("White 9.5", (243, 243, 242)), ("Neutral 8", (200, 200, 200)), ("Neutral 6.5", (160, 160, 160)),
    ("Neutral 5", (122, 122, 121)), ("Neutral 3.5", (85, 85, 85)), ("Black 2", (52, 52, 52)),
]

HDR_DIFFUSE_WHITE = 203.0  # BT.2408 reference white for SDR-relative content in HDR


def sdr_to_hdr_signal(rgb709_signal, target: Target, white_nits: float = HDR_DIFFUSE_WHITE):
    """Place an SDR (Rec.709, gamma 2.4) color into the HDR target's gamut signal at BT.2408 diffuse white."""
    lin709 = np.power(np.clip(np.asarray(rgb709_signal, float), 0, 1), 2.4)
    XYZ = cm.gamut_matrix("rec709") @ lin709
    lin_g = np.clip(np.linalg.solve(cm.gamut_matrix(target.gamut), XYZ), 0, None)
    return tuple(float(cm.pq_inverse_eotf(v * white_nits)) for v in lin_g)


def hdr_gray_levels(step_pct: float) -> list[float]:
    pts = list(np.arange(0, 100 + 1e-9, step_pct) / 100.0)
    return [float(p) for p in pts]


def grayscale(target: Target, step_pct: float, bits: int, extra_low: bool = False) -> list[Patch]:
    lv = sorted(set(hdr_gray_levels(step_pct) + ([0.01, 0.02, 0.03, 0.05, 0.075] if extra_low else [])))
    return [gray(v, bits) for v in lv]


def colors(target: Target, amps=(0.75,), secondaries=True, bits=8) -> list[Patch]:
    names = ["red", "green", "blue"] + (["cyan", "magenta", "yellow"] if secondaries else [])
    return [color(n, a, bits) for a in amps for n in names]


def saturation_sweep(target: Target, sats=(0.25, 0.5, 0.75, 1.0), amp=0.75, bits=8) -> list[Patch]:
    """Desaturated colors at constant stimulus (Calman-style saturation sweep, in linear light)."""
    out = []
    for name, vec in COLOR_VECS.items():
        for s in sats:
            lin_a = amp ** 2.4
            lin = np.array([lin_a * (1 - s) + lin_a * s * c for c in vec])
            sig = tuple(quantize(float(v ** (1 / 2.4)), bits) for v in lin)
            out.append(Patch(f"{name}_sat{int(s*100)}", f"{name.title()} {int(s*100)}% sat", sig, "color", amp))
    return out


def colorchecker(target: Target, bits=8) -> list[Patch]:
    out = []
    for name, rgb8 in COLORCHECKER:
        if target.hdr:
            sig = sdr_to_hdr_signal(np.array(rgb8) / 255.0, target)
            sig = tuple(quantize(v, bits) for v in sig)
        else:
            sig = tuple(quantize(v / 255.0, bits) for v in rgb8)
        out.append(Patch("cc_" + name.lower().replace(" ", "_").replace(".", ""), "CC " + name, sig, "color", max(sig)))
    return out


def rgb_cube(n: int, bits=8) -> list[Patch]:
    lv = [quantize(i / (n - 1), bits) for i in range(n)]
    out = []
    for r in lv:
        for g in lv:
            for b in lv:
                kind = "gray" if r == g == b else "color"
                out.append(Patch(f"cube_{r:.3f}_{g:.3f}_{b:.3f}", f"RGB {r*100:.0f}/{g*100:.0f}/{b*100:.0f}", (r, g, b), kind, max(r, g, b)))
    return out
