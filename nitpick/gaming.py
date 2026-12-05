"""HDR gaming advisor: HGiG vs TV tone mapping, per TV/firmware, per game, with a measurement check.

What HGiG is (in one paragraph, shown in the app):
  With HGiG the TV stops applying its own tone mapping in Game mode. It shows the HDR (PQ)
  signal as-is up to its real peak brightness and hard-clips above it. The console's HDR
  calibration (PS5 "Adjust HDR", Xbox "Calibrate HDR for games", Windows HDR Calibration)
  records that peak, and games that read the console calibration – or that have their own
  "peak brightness" slider – then tone-map once, in the game, to exactly what your TV can show.
  Without HGiG the TV and the game can both tone-map ("double tone mapping"), which usually
  looks brighter but less accurate, and highlights can be crushed or exaggerated.
"""
from __future__ import annotations

import math
import urllib.parse

from . import colormath as cm
from .targets import gray

# --- what each TV family offers (merged with optional profile data["hgig"]) ---------------
HGIG_DEFAULTS = {
    "LG": {"available": True, "where": "Game Optimizer → Tone Mapping Compensation (older: Picture → Advanced → Brightness → Dynamic Tone Mapping) → HGiG",
           "alternatives": {"static": "Dynamic Tone Mapping / Tone Mapping Compensation: Off", "dynamic": "Dynamic Tone Mapping: On"},
           "confidence": "high"},
    "Samsung": {"available": "depends on model year and firmware",
                "where": "Game Bar → Game Picture Expert / Game Picture Adjustment → Game HDR (or 'HDR10 Game') → Basic  (= HGiG)",
                "alternatives": {"static": "HDR Tone Mapping: Static (Game HDR off)", "dynamic": "Game HDR: Advanced / HDR Tone Mapping: Active"},
                "confidence": "moderate"},
}

SAMSUNG_YEAR_NOTES = {
    2019: (False, "2019 models have no HGiG. Set the console's max luminance where its test pattern just disappears."),
    2020: (None, "Look for 'Game HDR' in Game Mode Settings – availability varies by model."),
    2021: (True, "Game Mode Settings → Game HDR: On (= HGiG)."),
    2022: (True, "Game Mode Settings → Game HDR: On (= HGiG)."),
    2023: (True, "Game Bar → Game Picture Expert → Game HDR (= HGiG)."),
    2024: (None, "Firmware 2106 removed 'Game HDR' (HGiG) from several 2024 models (reported by owners). If it is missing, "
                 "use HDR Tone Mapping: Static as the closest alternative."),
    2025: (True, "Removed by an early firmware, restored in firmware 1131: Game Bar → Game Picture Adjustment → "
                 "'HDR10 Game' → Basic (= HGiG)."),
    2026: (None, "Check Game Bar → Game Picture Adjustment for 'Game HDR' / 'HDR10 Game: Basic'."),
}


def tv_support(profile) -> dict:
    brand = profile.data.get("brand", "")
    base = dict(HGIG_DEFAULTS.get(brand, {"available": None, "where": "Game mode → HDR / tone mapping → HGiG (if present)",
                                          "alternatives": {"static": "Tone mapping: Off/Static", "dynamic": "Dynamic tone mapping: On"},
                                          "confidence": "low"}))
    base.update(profile.data.get("hgig", {}))
    note = ""
    if brand == "Samsung" and profile.year in SAMSUNG_YEAR_NOTES:
        avail, note = SAMSUNG_YEAR_NOTES[profile.year]
        base["available"] = avail
    base["note"] = note
    return base


EXPLAINER = (
    "HGiG = the TV shows the game's HDR signal exactly, up to its real peak brightness, and leaves the "
    "brightness decisions to the console/game. Your console's HDR calibration tells games that peak. "
    "Result: highlights look the way the developer intended, no detail is lost or exaggerated, and every "
    "HGiG-aware game looks consistent. The catch: the picture can look a little darker than the TV's own "
    "'dynamic' tone mapping, and games that ignore the console calibration and have no peak-brightness slider "
    "may clip their brightest highlights.")


def advice(session, preference: str = "accurate", game_behavior: str = "unknown", game: str = "", console: str = "") -> dict:
    """preference: 'accurate' | 'balanced' | 'punchy'.
    game_behavior: 'system' (uses console calibration) | 'slider' (has its own peak/max-brightness slider)
                   | 'none' (neither) | 'unknown'."""
    sup = tv_support(session.profile)
    peak = getattr(session, "hgig_result", None) or {}
    clip = peak.get("clip_nits") or (session.hdr_peak and round(session.hdr_peak))
    has = sup.get("available")
    alt = sup.get("alternatives", {})
    steps, why = [], []
    if preference == "punchy":
        choice = "dynamic"
        why.append("You asked for maximum pop: the TV's dynamic tone mapping brightens the image scene by scene. "
                   "It is not accurate (it changes what the game intended) but many people prefer the look.")
    elif game_behavior == "none":
        choice = "static"
        why.append("This game ignores console calibration and has no peak-brightness slider, so it may send highlights "
                   "brighter than your TV can show. The TV's static tone mapping rolls those off smoothly instead of "
                   "clipping them – the best accurate choice for this game.")
    elif has is False:
        choice = "static"
        why.append("Your TV has no HGiG, so use static tone mapping and set the console calibration to where its "
                   "pattern just disappears.")
    else:
        choice = "hgig"
        why.append("HGiG gives the most accurate HDR gaming: one tone-mapping step, done by the game, matched to your TV.")
        if game_behavior == "system":
            why.append("This game reads the console's HDR calibration, so it will automatically match your TV.")
        elif game_behavior == "slider":
            why.append(f"Set the game's peak/max brightness slider to your TV's peak{f' (~{clip} nits)' if clip else ''} "
                       "and its paper-white / UI brightness to taste (≈ 200 nits is the HDR reference).")
        else:
            why.append("If the game has its own HDR peak slider, set it to your TV's peak; if it has none and highlights "
                       "look blown out, switch that game to static tone mapping.")
        if has is None:
            why.append("Your model/firmware may or may not show the HGiG option – see the note below.")

    tv_setting = {"hgig": sup.get("where"), "static": alt.get("static"), "dynamic": alt.get("dynamic")}[choice]
    steps.append({"where": "TV", "text": tv_setting})
    if session.profile.data.get("brand") == "LG":
        steps.append({"where": "TV", "text": "Game Optimizer → Prevent Input Delay: Boost; Game Genre: Standard"})
    ps5 = ("PS5: Settings → Screen and Video → Video Output → HDR: On When Supported; then Adjust HDR. "
           "On each of the first two screens press up until the symbol just disappears (with HGiG this lands at "
           f"your TV's peak{f', ~{clip} nits' if clip else ''}); on the third screen go all the way down.")
    xbox = ("Xbox Series X|S: Settings → General → TV & display options → Calibrate HDR for games. Adjust until the "
            "logo just disappears on the first two screens (your TV's peak), and as dark as possible on the black screen.")
    pc = ("Windows 11: Settings → Display → HDR → run the Windows HDR Calibration app; set 'Max luminance' where the "
          "pattern disappears.")
    for key, txt in (("ps5", ps5), ("xbox", xbox), ("pc", pc)):
        if not console or console == key:
            steps.append({"where": key.upper(), "text": txt})
    if choice == "hgig":
        steps.append({"where": "Game", "text": "In-game HDR: peak/max brightness = your TV peak; paper white / UI ≈ 200 nits; "
                                               "black level / shadows at the game's recommended neutral value."})
    q = urllib.parse.quote_plus(f"{game} HGIG system HDR calibration peak brightness setting") if game else None
    return {"choice": choice, "label": {"hgig": "Use HGiG", "static": "Use static tone mapping",
                                        "dynamic": "Use dynamic tone mapping"}[choice],
            "why": why, "steps": steps, "explainer": EXPLAINER, "tv": sup, "clip_nits": clip,
            "worth_it": worth_it(choice, game_behavior),
            "search_url": f"https://www.google.com/search?q={q}" if q else None,
            "how_to_tell": ("A game supports HGiG if it uses the console's HDR calibration (on PS5 games often skip their own HDR "
                            "setup and look right immediately) or if it lets you set a peak / max brightness in nits. If its only "
                            "HDR option is a vague 'brightness' slider, treat it as 'neither'.")}


def worth_it(choice, game_behavior) -> str:
    if choice == "hgig" and game_behavior in ("system", "slider"):
        return "Yes – this is exactly what HGiG is for: accurate highlights matched to your TV, no guessing."
    if choice == "hgig":
        return ("Usually yes. Most modern console HDR games either read the system calibration or offer a peak slider. "
                "If one game looks clipped or dim, use static tone mapping for that game only.")
    if choice == "static":
        return "Best accurate option here: highlights roll off smoothly instead of clipping."
    return "Brighter and punchier, but not accurate – the TV is reinterpreting the game's HDR."


# --- measurement: what is the TV actually doing in Game mode? ---------------------------
CHECK_NITS = (100, 200, 400, 600, 800, 1000, 1500, 2000, 4000, 10000)


def classify(points: list[tuple[float, float]]) -> dict:
    """points: (signal nits, measured nits). Returns behavior + clip point."""
    peak = max(y for _, y in points)
    below = [(s, y) for s, y in points if s <= 0.7 * peak and s >= 100]
    ratios = [y / s for s, y in below] or [1.0]
    mean_r = sum(ratios) / len(ratios)
    # where does output stop rising?
    clip_sig = next((s for (s, y), (s2, y2) in zip(points, points[1:]) if y2 < y * 1.02), points[-1][0])
    clip_nits = max(y for s, y in points if s <= clip_sig)
    # does it keep rising past the peak region (tone mapping compresses rather than clips)?
    rising_high = [y for s, y in points if s >= 2000]
    keeps_rising = len(rising_high) >= 2 and rising_high[-1] > rising_high[0] * 1.03
    near = [y / s for s, y in points if 0.6 * peak <= s <= 0.95 * peak]
    early_rolloff = bool(near) and min(near) < 0.88
    if mean_r > 1.12:
        kind, text = "dynamic", "Boosted / dynamic tone mapping: mid-tones are brighter than the HDR signal asks for."
    elif mean_r < 0.88 or keeps_rising or early_rolloff:
        kind, text = "tonemap", ("TV tone mapping: the TV rolls highlights off early to fit brighter content. "
                                 "HGiG is OFF (or not available).")
    else:
        kind, text = "hgig", (f"HGiG-style: tracks the HDR signal accurately and hard-clips at ≈ {clip_nits:.0f} nits. "
                              "HGiG is working.")
    return {"behavior": kind, "text": text, "clip_nits": round(clip_nits), "peak_nits": round(peak),
            "tracking_pct": round((mean_r - 1) * 100, 1), "points": points}


def run_check(session) -> dict:
    pts = []
    for n in CHECK_NITS:
        m = session.measure(gray(float(cm.pq_inverse_eotf(n)), session.s.bits))
        pts.append((float(n), float(m.XYZ[1])))
    res = classify(pts)
    session.hgig_result = res
    session.hdr_peak = max(session.hdr_peak or 0, res["peak_nits"])
    return res
