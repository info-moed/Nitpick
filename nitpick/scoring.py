"""Scores (0–100): calibration accuracy (before/after) and panel quality ("panel lottery").

Accuracy score: how close the picture is to the standard. Changes with calibration.
Panel score: properties calibration can't fix, compared with a typical well-calibrated
panel of the same technology. A single center-screen meter cannot see uniformity, so
uniformity only counts if you ran the uniformity step (meter moved to a 3x3/5x5 grid).

All tables and class references are deliberately conservative, documented here, and
editable. They are rough expectations for a technology class, NOT lab data for your model.
"""
from __future__ import annotations

import math

import numpy as np

from . import colormath as cm


def curve(x: float | None, pts) -> float | None:
    """Piecewise-linear map metric -> score (pts sorted by metric)."""
    if x is None or not math.isfinite(x):
        return None
    xs, ys = zip(*pts)
    return float(np.interp(x, xs, ys))


DE_AVG = [(0, 100), (0.5, 97), (1, 92), (2, 80), (3, 65), (5, 40), (8, 15), (12, 0)]
DE_MAX = [(0, 100), (1, 95), (2, 85), (3, 72), (5, 50), (8, 25), (15, 0)]
GAMMA_DEV = [(0, 100), (0.05, 95), (0.1, 85), (0.2, 65), (0.4, 30), (0.8, 0)]
SMOOTH = [(0, 100), (0.3, 92), (0.7, 78), (1.5, 52), (3, 20), (5, 0)]          # rms 2nd diff of RGB balance, %
NEARBLACK = [(0, 100), (2, 90), (4, 75), (7, 50), (12, 20), (20, 0)]          # ΔE00 chroma at ~5%
COVERAGE = [(0.6, 0), (0.75, 40), (0.85, 65), (0.92, 82), (0.97, 94), (1.0, 100)]
UNIF_DE = [(0, 100), (1, 94), (2, 82), (3, 68), (5, 42), (8, 15), (12, 0)]
UNIF_LUM = [(0, 100), (5, 92), (10, 78), (15, 62), (25, 35), (40, 0)]
CONTRAST = [(300, 0), (1000, 35), (3000, 60), (6000, 78), (15000, 92), (100000, 100)]

# Rough expectations for a *well-calibrated typical* panel of each technology class.
CLASS_REFERENCE = {
    "lcd":         {"resid_gray": 1.2, "resid_color": 2.0, "smooth": 0.6, "nearblack": 4.0, "coverage_p3": 0.80,
                    "contrast": 1500, "unif_de": 3.0, "unif_lum": 14},
    "lcd_qd":      {"resid_gray": 1.0, "resid_color": 1.6, "smooth": 0.5, "nearblack": 3.5, "coverage_p3": 0.90,
                    "contrast": 4000, "unif_de": 3.0, "unif_lum": 12},
    "lcd_miniled": {"resid_gray": 1.0, "resid_color": 1.5, "smooth": 0.5, "nearblack": 3.0, "coverage_p3": 0.92,
                    "contrast": 8000, "unif_de": 2.5, "unif_lum": 10},
    "woled":       {"resid_gray": 0.8, "resid_color": 1.3, "smooth": 0.4, "nearblack": 4.5, "coverage_p3": 0.96,
                    "contrast": 100000, "unif_de": 2.0, "unif_lum": 8},
    "qdoled":      {"resid_gray": 0.8, "resid_color": 1.2, "smooth": 0.4, "nearblack": 4.0, "coverage_p3": 0.99,
                    "contrast": 100000, "unif_de": 1.8, "unif_lum": 7},
    "other":       {"resid_gray": 1.2, "resid_color": 2.0, "smooth": 0.6, "nearblack": 4.0, "coverage_p3": 0.85,
                    "contrast": 3000, "unif_de": 3.0, "unif_lum": 12},
}

WEIGHTS = {"uniformity": 0.28, "calibratability": 0.22, "smoothness": 0.15, "nearblack": 0.12,
           "gamut": 0.13, "contrast": 0.10}


def _weighted(parts: dict) -> float | None:
    num = den = 0.0
    for k, v in parts.items():
        if v is None:
            continue
        num += WEIGHTS[k] * v
        den += WEIGHTS[k]
    return round(num / den, 1) if den else None


# ---------------------------------------------------------------------------
def accuracy_score(summary: dict | None, rows: list | None = None, hdr: bool = False) -> dict | None:
    if not summary:
        return None
    g_avg = curve(summary["gray_de"]["avg"], DE_AVG)
    g_max = curve(summary["gray_de"]["max"], DE_MAX)
    c_avg = curve(summary["color_de"]["avg"], DE_AVG)
    gam = None
    if rows and not hdr:
        d = [abs(r["gamma"] - r["target_gamma"]) for r in rows
             if r.get("gamma") and r.get("target_gamma") and 0.1 <= r["rgb"][0] <= 0.9]
        gam = curve(float(np.mean(d)), GAMMA_DEV) if d else None
    elif rows and hdr:
        d = [abs(r["lum_err_pct"]) for r in rows if r.get("gray") and "lum_err_pct" in r and 0.1 <= r["rgb"][0] <= 0.7]
        gam = curve(float(np.mean(d)) / 50.0, GAMMA_DEV) if d else None  # 10% luminance error ≈ 0.2 γ-equivalent
    parts = {"grayscale": g_avg, "grayscale_worst": g_max, "color": c_avg, "tracking": gam}
    w = {"grayscale": 0.45, "grayscale_worst": 0.15, "color": 0.25, "tracking": 0.15}
    num = sum(w[k] * v for k, v in parts.items() if v is not None)
    den = sum(w[k] for k, v in parts.items() if v is not None)
    return {"score": round(num / den, 1) if den else None, "parts": parts}


def _smoothness(rows) -> float | None:
    g = sorted((r for r in rows if r.get("gray") and r["rgb"][0] >= 0.1 and r.get("balance")), key=lambda r: r["rgb"][0])
    if len(g) < 4:
        return None
    B = np.array([r["balance"] for r in g])
    d2 = np.diff(B, n=2, axis=0)
    return float(np.sqrt(np.mean(d2 ** 2)))


def _nearblack(rows) -> float | None:
    nb = [r for r in rows if r.get("gray") and 0.03 <= r["rgb"][0] <= 0.075 and r.get("de_chroma") is not None]
    return float(np.mean([r["de_chroma"] for r in nb])) if nb else None


def _poly_area(P):
    if len(P) < 3:
        return 0.0
    x, y = np.array(P).T
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _clip(subject, clip):
    """Sutherland–Hodgman polygon clipping (convex clip polygon, CCW or CW)."""
    def inside(p, a, b, sgn):
        return sgn * ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) >= 0

    def inter(p, q, a, b):
        x1, y1, x2, y2 = *p, *q
        x3, y3, x4, y4 = *a, *b
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if den == 0:
            return q
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

    a0, b0, c0 = clip[0], clip[1], clip[2]
    sgn = 1 if ((b0[0] - a0[0]) * (c0[1] - a0[1]) - (b0[1] - a0[1]) * (c0[0] - a0[0])) > 0 else -1
    out = list(subject)
    for i in range(len(clip)):
        a, b = clip[i], clip[(i + 1) % len(clip)]
        inp, out = out, []
        if not inp:
            break
        s = inp[-1]
        for e in inp:
            if inside(e, a, b, sgn):
                if not inside(s, a, b, sgn):
                    out.append(inter(s, e, a, b))
                out.append(e)
            elif inside(s, a, b, sgn):
                out.append(inter(s, e, a, b))
            s = e
    return out


def gamut_coverage(primaries_xy: list, reference: str = "p3d65") -> float | None:
    """Fraction of the reference gamut covered, computed in CIE 1976 u'v'."""
    if len(primaries_xy) != 3:
        return None

    def uv(x, y):
        d = -2 * x + 12 * y + 3
        return (4 * x / d, 9 * y / d)

    meas = [uv(*p) for p in primaries_xy]
    ref = [uv(*p) for p in cm.gamut_primaries_xy(reference)]
    inter = _clip(meas, ref)
    return _poly_area(inter) / _poly_area(ref)


def panel_score(session, final: dict | None = None) -> dict:
    tech = session.profile.data.get("display_tech", "other")
    ref = dict(CLASS_REFERENCE.get(tech, CLASS_REFERENCE["other"]))
    ref.update(session.profile.data.get("reference", {}))
    final = final or session.snapshots.get("final") or {}
    rows = final.get("rows", [])
    summ = final.get("summary")
    m = {}
    if summ:
        m["resid_gray"] = summ["gray_de_chroma"]["max"]
        m["resid_color"] = summ["color_de"]["avg"]
    m["smooth"] = _smoothness(rows) if rows else None
    m["nearblack"] = _nearblack(rows) if rows else None
    prim = [(r["x"], r["y"]) for r in rows if r["pid"] in ("red_100", "green_100", "blue_100")]
    m["coverage_p3"] = gamut_coverage(prim) if len(prim) == 3 and session.target.hdr else None
    Lw = session.hdr_peak if session.target.hdr else session.Lw
    if Lw and session.Lb is not None:
        m["contrast"] = Lw / session.Lb if session.Lb > 1e-4 else 100000.0
    u = getattr(session, "uniformity", None)
    if u:
        m["unif_de"], m["unif_lum"] = u["max_de"], u["max_lum_dev_pct"]

    def parts_for(mm):
        cal = None
        if mm.get("resid_gray") is not None:
            cal = 0.6 * curve(mm["resid_gray"], DE_MAX) + 0.4 * (curve(mm.get("resid_color"), DE_AVG) or curve(mm["resid_gray"], DE_MAX))
        unif = None
        if mm.get("unif_de") is not None:
            unif = 0.6 * curve(mm["unif_de"], UNIF_DE) + 0.4 * curve(mm["unif_lum"], UNIF_LUM)
        return {"uniformity": unif, "calibratability": cal, "smoothness": curve(mm.get("smooth"), SMOOTH),
                "nearblack": curve(mm.get("nearblack"), NEARBLACK), "gamut": curve(mm.get("coverage_p3"), COVERAGE),
                "contrast": curve(mm.get("contrast"), CONTRAST)}

    mine = parts_for(m)
    # compare only on the components that were actually measured
    ref_parts = {k: (v if mine[k] is not None else None) for k, v in parts_for(ref).items()}
    s_me, s_ref = _weighted(mine), _weighted(ref_parts)
    verdict = None
    if s_me is not None and s_ref is not None:
        d = s_me - s_ref
        verdict = ("better than a typical calibrated panel" if d >= 5 else
                   "below a typical calibrated panel" if d <= -5 else "about what a typical calibrated panel achieves")
    caveats = []
    if mine["uniformity"] is None:
        caveats.append("Uniformity not measured – the biggest part of the panel lottery. Run the uniformity step (move the meter to 9 or 25 positions) for a real lottery score.")
    if session.s.room == "bright":
        caveats.append("Bright room: near-black results may include ambient light leaking under the meter.")
    return {"score": s_me, "reference_score": s_ref, "verdict": verdict, "parts": mine,
            "reference_parts": ref_parts, "metrics": m, "reference_metrics": ref, "technology": tech,
            "caveats": caveats}


def report_scores(session) -> dict:
    hdr = session.target.hdr
    b = session.snapshots.get("baseline")
    f = session.snapshots.get("final")
    before = accuracy_score(b["summary"], b["rows"], hdr) if b else None
    after = accuracy_score(f["summary"], f["rows"], hdr) if f else None
    panel_before = panel_score(session, b) if b else None
    panel_after = panel_score(session, f) if f else None
    return {"accuracy_before": before, "accuracy_after": after, "panel": panel_after or panel_before,
            "panel_before": panel_before}
