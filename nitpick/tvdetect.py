"""Identify the connected TV from its EDID (parser vendored from DisplayCAL) and pick a profile."""
from __future__ import annotations

import re
import sys

from .vendor import displaycal_edid as ed

SAMSUNG_YEAR = {"R": 2019, "T": 2020, "A": 2021, "B": 2022, "C": 2023, "D": 2024, "F": 2025, "H": 2026}
LG_OLED_YEAR = {"9": 2019, "X": 2020, "1": 2021, "2": 2022, "3": 2023, "4": 2024, "5": 2025, "6": 2026}


def year_from_model(brand: str, name: str) -> int | None:
    n = (name or "").upper().replace(" ", "")
    if brand == "Samsung":
        m = re.search(r"(?:QN|QE|UN|UE|Q)?\d{0,3}Q?N?\d{2,3}([RTABCDFH])", n) or re.search(r"[QS]\d{2}([RTABCDFH])\b", n)
        if m:
            return SAMSUNG_YEAR.get(m.group(1))
    if brand == "LG":
        m = re.search(r"OLED\d{2}([ABCGMZ])([X1-6])", n) or re.search(r"\b([ABCGMZ])([X1-6])\b", n)
        if m:
            return LG_OLED_YEAR.get(m.group(2))
    return None


def panel_from_model(brand: str, name: str) -> str | None:
    """LG's panel type from the model name (e.g. OLED55C5PUA): the tandem OLED is in the G and M series from 2025 and
    in the 77"/83" C series from 2026; other OLEDs are WOLED."""
    m = re.search(r"OLED(\d{2})([ABCGMZ])([X1-6])", (name or "").upper().replace(" ", ""))
    if brand != "LG" or not m:
        return None
    size, series, year = int(m.group(1)), m.group(2), LG_OLED_YEAR.get(m.group(3)) or 0
    tandem = (series in "GM" and year >= 2025) or (series == "C" and year >= 2026 and size >= 77)
    return "woled_tandem" if tandem else "woled"


def detect() -> list[dict]:
    if sys.platform != "darwin":
        return []
    out = []
    for raw in ed.edids_darwin():
        try:
            d = ed.parse_edid(raw)
        except Exception:
            continue
        brand = d.get("manufacturer", d.get("manufacturer_id"))
        name = d.get("monitor_name") or d.get("ascii") or ""
        out.append({"brand": brand, "name": name, "edid_year": d.get("year_of_manufacture"),
                    "model_year": year_from_model(brand, name),
                    "edid_id": d.get("hash")})   # differs per TV (its EDID holds a serial number), stable per TV
    return out


def pick_profile(db, brand: str, year: int | None) -> tuple[str, int] | None:
    cands = [p for p in db.list() if (p["brand"] or "").lower() == (brand or "").lower()]
    if not cands:
        return None
    if year:
        for p in cands:
            if year in p["years"]:
                return p["id"], year
        # closest family by year
        best = min(cands, key=lambda p: min(abs(y - year) for y in p["years"]))
        return best["id"], min(best["years"], key=lambda y: abs(y - year))
    newest = max(cands, key=lambda p: max(p["years"]))
    return newest["id"], max(newest["years"])
