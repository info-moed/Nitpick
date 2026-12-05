"""Calibration targets and patch definitions."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from . import colormath as cm


@dataclass
class Target:
    key: str
    label: str
    hdr: bool
    gamut: str = "rec709"          # colors are judged against these primaries
    container: str = "rec709"      # signal container (rec2020 for HDR10)
    eotf: str = "bt1886"           # bt1886 | power | pq
    gamma: float = 2.4             # for eotf == "power"
    white_xy: tuple = cm.D65_xy
    peak_nits: float | None = None  # None = use measured peak (max-brightness workflow)
    hdr_peak_nits: float | None = None  # HDR: display's measured/declared peak (tone-map/clip point)
    # quality gates
    gate_gray_de: float = 1.5
    gate_gray_de_warn: float = 2.0
    gate_gamma: float = 0.10
    gate_eotf_pct: float = 10.0     # HDR luminance tracking, ±%
    gate_color_de: float = 2.0
    gate_white_lum_pct: float = 3.0  # interactive adjustment: ±% from luminance target

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        if "white_xy" in d:
            d["white_xy"] = tuple(d["white_xy"])
        return cls(**d)

    # ------------------------------------------------------------------
    def M(self) -> np.ndarray:
        return cm.gamut_matrix(self.gamut)

    def white_XYZ(self, Y: float) -> np.ndarray:
        return cm.xy_to_XYZ(*self.white_xy, Y)

    def hlg_display(self, rgb_signal, Lw: float, Lb: float) -> np.ndarray:
        """BT.2100 HLG: inverse OETF -> OOTF (system gamma from nominal peak) -> display linear (cd/m^2)."""
        a, b, c = 0.17883277, 0.28466892, 0.55991073
        E = np.asarray(rgb_signal, dtype=float)
        scene = np.where(E <= 0.5, E ** 2 / 3.0, (np.exp((E - c) / a) + b) / 12.0)
        gamma = 1.2 + 0.42 * np.log10(max(Lw, 1.0) / 1000.0)
        Ys = float(cm.gamut_matrix(self.container)[1] @ scene)
        beta = Lb
        return Lw * (Ys ** (gamma - 1.0) if Ys > 0 else 0.0) * scene + beta

    def channel_eotf(self, v, Lw: float, Lb: float):
        """Absolute luminance a single channel would produce if it were white (cd/m^2)."""
        if self.eotf == "pq":
            L = cm.pq_eotf(v)
            if self.hdr_peak_nits:
                L = np.minimum(L, self.hdr_peak_nits)
            return L
        if self.eotf == "power":
            return cm.power_eotf(v, self.gamma, Lw, Lb)
        return cm.bt1886_eotf(v, Lw, Lb)

    def target_XYZ(self, rgb_signal, Lw: float, Lb: float) -> np.ndarray:
        """Absolute target XYZ for a signal triplet given in *gamut* coordinates.

        SDR: per-channel EOTF (white = Lw, black = Lb).
        HDR: per-channel ST 2084 (absolute), clipped at the display peak if set.
        """
        rgb = np.asarray(rgb_signal, dtype=float)
        if self.eotf == "hlg":
            return self.M() @ self.hlg_display(rgb, Lw, Lb)
        lin = np.array([self.channel_eotf(v, Lw, Lb) for v in rgb], dtype=float)
        return self.M() @ lin  # M has white Y = 1, so a channel at L nits contributes L * row

    def target_Y_gray(self, v: float, Lw: float, Lb: float) -> float:
        if self.eotf == "hlg":
            return float(self.target_XYZ((v, v, v), Lw, Lb)[1])
        return float(self.channel_eotf(v, Lw, Lb))

    def signal_in_container(self, rgb_gamut_signal) -> np.ndarray:
        """Convert a gamut-space signal to container signal (e.g. P3 patch inside BT.2020 HDR10)."""
        rgb = np.asarray(rgb_gamut_signal, dtype=float)
        if self.gamut == self.container:
            return rgb
        Mg, Mc = cm.gamut_matrix(self.gamut), cm.gamut_matrix(self.container)
        if self.eotf == "pq":
            lin = np.array([cm.pq_eotf(v) for v in rgb])
            lin_c = np.linalg.solve(Mc, Mg @ lin)
            return np.array([cm.pq_inverse_eotf(max(v, 0.0)) for v in lin_c])
        lin = rgb ** 2.4
        lin_c = np.clip(np.linalg.solve(Mc, Mg @ lin), 0, 1)
        return lin_c ** (1 / 2.4)


TARGETS = {
    "sdr_movie": Target("sdr_movie", "SDR Movie (Rec.709 / BT.1886 / D65)", hdr=False),
    "sdr_game": Target("sdr_game", "SDR Game Mode (Rec.709 / gamma 2.2 / D65)", hdr=False, eotf="power", gamma=2.2),
    "hdr_movie": Target("hdr_movie", "HDR10 Movie (ST.2084 / D65, P3 in BT.2020)", hdr=True,
                        gamut="p3d65", container="rec2020", eotf="pq", gate_color_de=3.0),
    "dv": Target("dv", "Dolby Vision (PQ / D65, P3 in BT.2020) – patterns from USB/external source", hdr=True,
                 gamut="p3d65", container="rec2020", eotf="pq", gate_color_de=3.0),
    "hlg": Target("hlg", "HLG (BT.2100, system gamma from peak)", hdr=True,
                  gamut="rec2020", container="rec2020", eotf="hlg", gate_color_de=3.0),
    "hdr_game": Target("hdr_game", "HDR Game Mode (ST.2084 / D65, P3 in BT.2020, HGiG if available)", hdr=True,
                       gamut="p3d65", container="rec2020", eotf="pq", gate_color_de=3.0),
}


# ---------------------------------------------------------------------------
# Patches
# ---------------------------------------------------------------------------
@dataclass
class Patch:
    pid: str
    label: str
    rgb: tuple                      # signal in target gamut coordinates
    kind: str = "gray"              # gray | color | black | white
    level: float = 0.0              # stimulus level (gray) or amplitude (color)

    def to_dict(self):
        return asdict(self)


def quantize(v: float, bits: int = 8) -> float:
    """Targets are computed from the code value actually sent, not the nominal %."""
    n = (1 << bits) - 1
    return round(v * n) / n


MODE_TARGET = {
    "sdr_movie": "sdr_movie", "sdr_game": "sdr_game",
    "hdr10_movie": "hdr_movie", "hdr10_game": "hdr_game",
    "hdr10plus_movie": "hdr_movie", "hdr10plus_game": "hdr_game",
    "dv_movie": "dv", "dv_game": "dv", "hlg": "hlg",
}

MODE_LABELS = {
    "sdr_movie": "SDR Movie", "sdr_game": "SDR Game (low lag)",
    "hdr10_movie": "HDR10 Movie", "hdr10_game": "HDR10 Game (low lag)",
    "hdr10plus_movie": "HDR10+ Movie", "hdr10plus_game": "HDR10+ Gaming",
    "dv_movie": "Dolby Vision Movie", "dv_game": "Dolby Vision Game", "hlg": "HLG",
}


def gray(level: float, bits: int = 8) -> Patch:
    q = quantize(level, bits)
    pct = round(level * 100, 2)
    pct_s = f"{pct:g}"
    return Patch(f"gray_{pct_s}", f"{pct_s}% gray", (q, q, q), "black" if level == 0 else ("white" if level >= 1 else "gray"), q)


COLOR_VECS = {
    "red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1),
    "cyan": (0, 1, 1), "magenta": (1, 0, 1), "yellow": (1, 1, 0),
}


def color(name: str, amp: float, bits: int = 8) -> Patch:
    q = quantize(amp, bits)
    v = tuple(q * c for c in COLOR_VECS[name])
    return Patch(f"{name}_{round(amp*100)}", f"{name.title()} {round(amp*100)}%", v, "color", q)
