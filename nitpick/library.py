"""My TVs: every finished calibration saved under the TV's name ("Den room", "Kitchen" …), with all its settings,
and a reminder when it's time to re-check. Stored in ~/Library/Application Support/Nitpick/tvs.json.

Re-check intervals are rules of thumb, not a standard: panels drift most in their first few hundred hours, and
OLEDs drift more than LCDs. A re-check is just the final check: if it still passes, nothing needs changing.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

from .log import log
from .targets import MODE_LABELS
from .tvdb import user_dir

DAY = 86400
RECHECK_DAYS = {"oled": (90, 182), "lcd": (182, 365)}   # (after the first calibration, after later ones)
SOON_DAYS = 14
FIRST_ROUND_DAYS = 30   # calibrations this close to the first one count as the first round
DEMO = False            # Demo Mode keeps its made-up TVs and sessions apart from the real ones (set by server.App)
_lock = threading.Lock()   # load → change → save, one at a time (a rename can land while a check finishes)


def path():
    return user_dir().parent / ("tvs-demo.json" if DEMO else "tvs.json")


def load() -> dict:
    p = path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return {"tvs": []}
    except ValueError:   # damaged (e.g. edited by hand): set it aside, the next save must not overwrite it
        os.replace(p, p.with_name(p.name + ".bad"))
        log.warning("%s could not be read; kept as %s.bad and started a new list", p.name, p.name)
        return {"tvs": []}


def save(lib: dict):
    """Write to a temporary file first, so a crash mid-write can't destroy the library."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(lib, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def find(lib: dict, name: str):
    return next((t for t in lib["tvs"] if t["name"].strip().lower() == name.strip().lower()), None)


def status(tv: dict, now: float | None = None) -> dict:
    """When this TV should be re-checked, from its latest calibration and its panel type."""
    cals = tv.get("calibrations") or []
    if not cals:
        return {"state": "none"}
    now = now or time.time()
    first_cal, last = min(c["date"] for c in cals), max(c["date"] for c in cals)
    oled = tv.get("display_tech") in ("woled", "qdoled")
    first, later = RECHECK_DAYS["oled" if oled else "lcd"]
    due = last + (first if last - first_cal <= FIRST_ROUND_DAYS * DAY else later) * DAY
    days = (due - now) / DAY
    return {"state": "due" if days <= 0 else "soon" if days <= SOON_DAYS else "ok", "last": last, "next": due,
            "days_left": int(days)}


def summary(now: float | None = None) -> list:
    return [{**t, "status": status(t, now)} for t in load()["tvs"]]


def last_settings(name: str, mode: str) -> dict:
    """The values the TV was left with by its latest calibration of this mode: {control id: value}."""
    tv = find(load(), name) if name.strip() else None
    cals = [c for c in (tv or {}).get("calibrations", []) if c["mode"] == mode]
    return {s["cid"]: s["value"] for s in max(cals, key=lambda c: c["date"])["settings"]} if cals else {}


def network(name: str) -> str | None:
    """The address this TV had on the home network when Nitpick last connected to it (none when its firmware
    blocks picture settings: connecting again only makes the TV ask to pair)."""
    tv = find(load(), name) if name.strip() else None
    return None if (tv or {}).get("lg_blocked") else (tv or {}).get("lg_host")


def network_blocked(name: str) -> str | None:
    tv = find(load(), name) if name and name.strip() else None
    return (tv or {}).get("lg_blocked")


def remember_network(name: str, host: str, model: str | None = None, blocked: str | None = None):
    """Keep the TV's network address under its name, so the next session connects by itself."""
    if not name.strip():
        return
    with _lock:
        lib = load()
        tv = find(lib, name)
        if tv is None:
            tv = {"id": uuid.uuid4().hex[:12], "name": name.strip(), "created": time.time(), "calibrations": []}
            lib["tvs"].append(tv)
        tv.update(lg_host=host, model=model or tv.get("model"))
        if blocked:   # the TV's firmware keeps picture settings from Nitpick: don't keep asking it to pair
            tv["lg_blocked"] = blocked
        else:
            tv.pop("lg_blocked", None)
        save(lib)


def measured(snapshot: dict) -> dict | None:
    """The numbers a summary shows, from a before/after sweep."""
    s = (snapshot or {}).get("summary")
    if not s:
        return None
    pick = lambda k, f: (s.get(k) or {}).get(f)   # noqa: E731
    return {"gray_de": pick("gray_de", "avg"), "gray_de_max": pick("gray_de", "max"), "color_de": pick("color_de", "avg"),
            "color_de_max": pick("color_de", "max"), "gamma": s.get("avg_gamma"), "white_nits": snapshot.get("Lw"),
            "peak_nits": snapshot.get("hdr_peak")}


def by_edid(detected) -> dict | None:
    """The saved TV that is plugged in now: by its EDID fingerprint, or else the only saved TV of that brand and
    model year (TVs saved before Nitpick kept fingerprints)."""
    tvs = [t for t in load()["tvs"] if t.get("calibrations")]
    ids = {d.get("edid_id") for d in detected if d.get("edid_id")}
    hit = next((t for t in tvs if ids & set(t.get("edid") or [])), None)
    if hit or not detected:
        return hit
    same = [t for t in tvs if not t.get("edid") and any(
        t.get("brand") == d.get("brand") and t.get("year") in (d.get("model_year"), d.get("edid_year")) for d in detected)]
    return same[0] if len(same) == 1 else None


def record(session, name: str, model: str | None = None, correction: str | None = None,
           report: str | None = None, edid_id: str | None = None) -> dict:
    """Save a finished calibration under the TV's name (created on first use). Returns the TV entry."""
    with _lock:
        return _record(load(), session, name, model, correction, report, edid_id)


def _record(lib, session, name, model, correction, report, edid_id=None) -> dict:
    name = name.strip() or f"{session.profile.data.get('brand', '')} TV".strip()
    tv = find(lib, name)
    if tv is None:
        tv = {"id": uuid.uuid4().hex[:12], "name": name, "created": time.time(), "calibrations": []}
        lib["tvs"].append(tv)
    p = session.profile
    tv.update(profile=p.id, profile_name=p.name, brand=p.data.get("brand"), year=p.year, panel=session.s.panel,
              display_tech=p.data.get("display_tech"), model=model or tv.get("model"))
    if edid_id and edid_id not in tv.setdefault("edid", []):
        tv["edid"].append(edid_id)
    final = session.snapshots.get("final") or {}
    base = session.snapshots.get("baseline") or {}
    before_values = base.get("values") or {}   # what the TV had when the starting point was measured
    sc = session.scores()
    acc_b, acc_a, panel = sc.get("accuracy_before") or {}, sc.get("accuracy_after") or {}, sc.get("panel") or {}
    tv["calibrations"].append({
        "date": time.time(), "mode": session.s.mode, "mode_label": MODE_LABELS.get(session.s.mode, session.s.mode),
        "picture_mode": p.mode(session.s.mode).get("picture_mode"), "accuracy": session.s.accuracy,
        "score_before": acc_b.get("score"), "score_after": acc_a.get("score"), "panel_score": panel.get("score"),
        "checklist": [{"area": c["area"], "status": c["status"], "worst": c["worst"]}
                      for c in (session.final_checklist(final) if final.get("rows") else [])],
        "white_nits": session.Lw, "hdr_peak": session.hdr_peak, "correction": correction, "report": report,
        "settings": [{"cid": c.cid, "label": c.label, "path": c.path, "value": session.values[c.cid],
                      "before": before_values.get(c.cid), "changed": session.values[c.cid] != c.default}
                     for c in session.controls.values()],
        "measured": {"before": measured(base), "after": measured(final)},
    })
    save(lib)
    return tv


def rename(tv_id: str, name: str) -> dict:
    with _lock:
        return _rename(load(), tv_id, name)


def _rename(lib, tv_id, name) -> dict:
    tv = next((t for t in lib["tvs"] if t["id"] == tv_id), None)
    if tv is None:
        raise KeyError("No such TV")
    if not name.strip():
        raise ValueError("A TV needs a name")
    other = find(lib, name)
    if other and other is not tv:
        raise ValueError(f"There is already a TV called {other['name']}")
    tv["name"] = name.strip()
    save(lib)
    return tv


def delete(tv_id: str):
    with _lock:
        lib = load()
        lib["tvs"] = [t for t in lib["tvs"] if t["id"] != tv_id]
        save(lib)
