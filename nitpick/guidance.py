"""Guidance engine: turn measurements into concrete remote-control moves.

Model
-----
For one adjustment problem (e.g. the 2-point white balance) we pick a small
feature vector f that is zero when the display is on target, and a set of
integer TV controls u. Around the current state f(u + du) ≈ f(u) + J du.

* J starts from per-TV priors in the TV database ("how much does one click of
  R Gain move red at 80%?"). Those are rough by design.
* After the user applies a suggestion and we re-measure, J is corrected with a
  Broyden rank-1 update from the observed change. Two or three rounds are
  usually enough for the solver to know the real sensitivity of *this* TV,
  including the sign of controls whose direction isn't documented.
* The suggested move is a damped least-squares step rounded to integers with
  a local integer search, then clamped to the control ranges.

Every suggestion carries a prediction (feature values and ΔE00 after the move)
so the re-test can report predicted vs. actual.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import numpy as np

from . import colormath as cm


# ---------------------------------------------------------------------------
# Generic linearized solver with Broyden learning
# ---------------------------------------------------------------------------
@dataclass
class LinearSolver:
    cids: list
    fnames: list
    J: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    penalty: np.ndarray | None = None     # per-control cost (prefer moving cheap controls)
    rel_damping: float = 0.02      # Tikhonov weight relative to each control's per-click effect
    max_step: int = 20
    last_f: np.ndarray | None = None
    last_u: np.ndarray | None = None
    pending: np.ndarray | None = None
    updates: int = 0

    def __post_init__(self):
        self.J = np.asarray(self.J, dtype=float)
        self.J0 = self.J.copy()
        self.moved = np.zeros(len(self.cids), bool)
        self.eff = {}
        if self.penalty is None:
            self.penalty = np.ones(len(self.cids))

    # -- learning ---------------------------------------------------------
    def observe(self, f: np.ndarray, u: np.ndarray):
        """Record a measurement at control state u. Learns from the change since last time."""
        f = np.asarray(f, dtype=float)
        u = np.asarray(u, dtype=float)
        if not np.all(np.isfinite(f)):
            return
        if self.last_f is not None and self.last_u is not None:
            du = u - self.last_u
            if np.any(du != 0):
                self.moved |= du != 0
                df = f - self.last_f
                for j in np.nonzero(du)[0]:
                    pj = self.J[:, j] * du[j]
                    nn = float(pj @ pj)
                    if nn > 0:
                        e = float(df @ pj) / nn
                        self.eff[self.cids[j]] = e
                        if e < -0.5 and np.count_nonzero(du) == 1:
                            # control works the opposite way to the prior: flip its sign
                            self.J0[:, j] *= -1
                            self.J[:, j] = self.J0[:, j] * min(abs(e), 6.0)
                pred = self.J @ du
                denom = float(du @ du)
                corr = np.outer(df - pred, du) / denom
                self.J = self.J + corr
                self._sanitize()
                self.updates += 1
        self.last_f, self.last_u = f, u

    def efficacy(self) -> dict:
        """Observed / predicted effect of each control's last move (≈0 → the control is saturated)."""
        return dict(self.eff)

    def _sanitize(self):
        """Keep learning physical: own-effects keep their sign and stay within 0.15x–6x of the prior;
        cross-effects (zero in the prior) are capped at half the column's prior magnitude."""
        J, J0 = self.J, self.J0
        for j in range(J.shape[1]):
            cap = 0.5 * float(np.max(np.abs(J0[:, j]))) if np.any(J0[:, j]) else 1e-3
            for i in range(J.shape[0]):
                p = J0[i, j]
                if p == 0:
                    J[i, j] = float(np.clip(J[i, j], -cap, cap))
                else:
                    lo, hi = sorted((0.15 * p, 6.0 * p))
                    J[i, j] = float(np.clip(J[i, j], lo, hi))

    # -- suggestion -------------------------------------------------------
    def suggest(self, f: np.ndarray, u: np.ndarray):
        f = np.asarray(f, dtype=float)
        if not np.all(np.isfinite(f)):
            raise ValueError("Measurement produced non-finite values (meter saturated or patch not showing?)")
        u = np.asarray(u, dtype=float)
        n = len(self.cids)
        colnorm = np.maximum(np.linalg.norm(self.J, axis=0), 1e-12)
        W = np.diag(np.sqrt(self.rel_damping) * self.penalty * colnorm)
        A = np.vstack([self.J, W])
        b = np.concatenate([-f, np.zeros(n)])
        du_cont, *_ = np.linalg.lstsq(A, b, rcond=None)
        du_cont = np.clip(du_cont, -self.max_step, self.max_step)
        du_cont = np.clip(du_cont, self.lo - u, self.hi - u)

        def cost(du):
            r = f + self.J @ du
            return float(r @ r) + self.rel_damping * float(np.sum((self.penalty * colnorm * du) ** 2))

        best = np.round(du_cont)
        best = np.clip(best, self.lo - u, self.hi - u)
        # local integer search (n is small: <= 4 controls per problem)
        if n <= 4:
            cands = itertools.product(*[(-1, 0, 1)] * n)
            base = best.copy()
            bc = cost(base)
            for d in cands:
                c = np.clip(base + np.array(d), self.lo - u, self.hi - u)
                cc = cost(c)
                if cc < bc - 1e-15:
                    best, bc = c, cc
        return best.astype(int), f + self.J @ best


# ---------------------------------------------------------------------------
# Feature helpers
# ---------------------------------------------------------------------------
def linear_rgb(XYZ, M_inv) -> np.ndarray:
    return M_inv @ np.asarray(XYZ, dtype=float)


def balance_features(XYZ, M_inv, anchor: int) -> np.ndarray:
    """ln(channel / anchor) for the two non-anchor channels (0 = neutral at target white)."""
    rgb = np.maximum(linear_rgb(XYZ, M_inv), 1e-9)
    others = [i for i in range(3) if i != anchor]
    return np.log(rgb[others] / rgb[anchor])


def xyz_from_balance(feat, anchor: int, Y: float, M: np.ndarray) -> np.ndarray:
    rgb = np.ones(3)
    others = [i for i in range(3) if i != anchor]
    rgb[others] = np.exp(feat)
    XYZ = M @ rgb
    return XYZ * (Y / XYZ[1])


def gray_errors(XYZ, target_XYZ, ref_white_XYZ) -> dict:
    """ΔE00 full (incl. luminance) and chroma-only (target scaled to measured Y)."""
    XYZ = np.asarray(XYZ, float)
    T = np.asarray(target_XYZ, float)
    lab_m = cm.XYZ_to_Lab(XYZ, ref_white_XYZ)
    lab_t = cm.XYZ_to_Lab(T, ref_white_XYZ)
    T_c = T * (XYZ[1] / T[1]) if T[1] > 0 else T
    lab_tc = cm.XYZ_to_Lab(T_c, ref_white_XYZ)
    return {"de": cm.delta_e_2000(lab_m, lab_t), "de_chroma": cm.delta_e_2000(lab_m, lab_tc)}


def balance_percent(XYZ, M_inv) -> list[float]:
    """DisplayCAL-style RGB bars: each channel's deviation in % from the neutral mean."""
    rgb = np.maximum(linear_rgb(XYZ, M_inv), 1e-12)
    m = float(np.mean(rgb))
    return [float((v / m - 1) * 100) for v in rgb]


# ---------------------------------------------------------------------------
# Priors (overridable per TV profile; units: change in log linear light per click)
# ---------------------------------------------------------------------------
DEFAULT_PRIORS = {
    "gain_high": 0.008, "gain_low": 0.006,
    "offset_high": 0.002, "offset_low": 0.012,
    "multipoint_signal": 0.0011,      # signal-domain change per click of a multipoint control
    "gamma_per_step": -0.06,          # change in point gamma per click of the gamma slider
    "pq_per_step": 0.03,              # change in ln(luminance) per click of the ST.2084 slider
    "backlight_per_step": 0.02,       # change in ln(peak) per click of backlight / OLED light
    "cms_rgb_per_step": 0.0025,       # linear (white-relative) change per click, RGB-style CMS
    "cms_lum_per_step": 0.5,          # ΔL* per click, LG-style CMS
    "cms_sat_per_step": 1.0,          # ΔC* per click
    "cms_hue_per_step": 0.6,          # Δh° per click
    "display_gamma": 2.3,
}

CH = "rgb"


def two_point_solver(controls: dict, anchor: int, levels: tuple, priors: dict) -> LinearSolver:
    """Features: [ln(o1/a)@low, ln(o2/a)@low, ln(o1/a)@high, ln(o2/a)@high]."""
    others = [i for i in range(3) if i != anchor]
    cids, cols = [], []
    for kind in ("offset", "gain"):
        for ch in others:
            cid = f"wb2.{CH[ch]}_{kind}"
            if cid not in controls:
                continue
            col = np.zeros(4)
            s_lo, s_hi = priors[f"{kind}_low"], priors[f"{kind}_high"]
            k = others.index(ch)
            col[k] = s_lo
            col[2 + k] = s_hi
            cids.append(cid)
            cols.append(col)
    J = np.column_stack(cols)
    lo = np.array([controls[c]["min"] for c in cids], float)
    hi = np.array([controls[c]["max"] for c in cids], float)
    fn = [f"ln({CH[o]}/{CH[anchor]})@{int(levels[i//2]*100)}%" for i in range(2) for o in others]
    return LinearSolver(cids, fn, J, lo, hi)


def multipoint_solver(controls: dict, pct: int, level: float, M: np.ndarray, priors: dict,
                      with_luminance: bool, anchor: int = 1) -> LinearSolver:
    """Per-point: features [ln(r/g), ln(b/g)] (+ ln(Y/Ytarget)); controls R/G/B at that point."""
    cids = [f"wbmp.{pct}.{c}" for c in CH if f"wbmp.{pct}.{c}" in controls]
    if anchor != 1 and not with_luminance:
        cids = [c for c in cids if CH.index(c[-1]) != anchor]  # saturated channel is held, not moved
    gamma = priors["display_gamma"]
    s = gamma * priors["multipoint_signal"] / max(level, 0.02)
    w = M[1] / M[1].sum()
    others = [i for i in range(3) if i != anchor]
    nf = 3 if with_luminance else 2
    cols = []
    for cid in cids:
        ch = CH.index(cid[-1])
        col = np.zeros(nf)
        for k, o in enumerate(others):
            if ch == o:
                col[k] = s
            elif ch == anchor:
                col[k] = -s
        if with_luminance:
            col[2] = s * w[ch]
        cols.append(col)
    J = np.column_stack(cols)
    lo = np.array([controls[c]["min"] for c in cids], float)
    hi = np.array([controls[c]["max"] for c in cids], float)
    pen = np.array([3.0 if (CH.index(c[-1]) == anchor and not with_luminance) else 1.0 for c in cids])
    fn = [f"ln({CH[o]}/{CH[anchor]})" for o in others] + (["ln(Y/Yt)"] if with_luminance else [])
    return LinearSolver(cids, fn, J, lo, hi, penalty=pen)


def scalar_solver(cid: str, controls: dict, slope: float, fname: str) -> LinearSolver:
    c = controls[cid]
    return LinearSolver([cid], [fname], np.array([[slope]]), np.array([c["min"]], float),
                        np.array([c["max"]], float), max_step=4)


def cms_rgb_solver(controls: dict, color: str, amp_lin: float, priors: dict) -> LinearSolver:
    cids = [f"cms.{color}.{c}" for c in CH if f"cms.{color}.{c}" in controls]
    s = priors["cms_rgb_per_step"] * max(amp_lin, 0.05)
    J = np.zeros((3, len(cids)))
    for j, cid in enumerate(cids):
        J[CH.index(cid[-1]), j] = s
    lo = np.array([controls[c]["min"] for c in cids], float)
    hi = np.array([controls[c]["max"] for c in cids], float)
    return LinearSolver(cids, ["Δr", "Δg", "Δb"], J, lo, hi)


def cms_lch_solver(controls: dict, color: str, priors: dict) -> LinearSolver:
    order = [("lum", "ΔL*", priors["cms_lum_per_step"]), ("sat", "ΔC*", priors["cms_sat_per_step"]),
             ("hue", "Δh°", priors["cms_hue_per_step"])]
    cids, fn, diag = [], [], []
    for key, name, s in order:
        cid = f"cms.{color}.{key}"
        if cid in controls:
            cids.append(cid)
            diag.append(s)
        fn.append(name)
    J = np.zeros((3, len(cids)))
    for j, cid in enumerate(cids):
        J[["lum", "sat", "hue"].index(cid.split(".")[-1]), j] = diag[j]
    lo = np.array([controls[c]["min"] for c in cids], float)
    hi = np.array([controls[c]["max"] for c in cids], float)
    return LinearSolver(cids, fn, J, lo, hi)


def lch_features(XYZ, target_XYZ, ref_white) -> np.ndarray:
    lm = cm.Lab_to_LCh(cm.XYZ_to_Lab(XYZ, ref_white))
    lt = cm.Lab_to_LCh(cm.XYZ_to_Lab(target_XYZ, ref_white))
    dh = (lm[2] - lt[2] + 180) % 360 - 180
    return np.array([lm[0] - lt[0], lm[1] - lt[1], dh])


def lab_from_lch_features(f, target_XYZ, ref_white) -> np.ndarray:
    lt = cm.Lab_to_LCh(cm.XYZ_to_Lab(target_XYZ, ref_white))
    return cm.LCh_to_Lab([lt[0] + f[0], max(lt[1] + f[1], 0), lt[2] + f[2]])
