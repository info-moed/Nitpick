"""Local web UI + JSON API (stdlib only). Binds to 127.0.0.1.

The wizard UI runs in your browser on the Mac's own screen; patches go full-screen on the TV.
Long steps run in a background job; the UI polls /api/job. A step that needs you
(move the meter, start a USB pattern file) raises a prompt that the UI answers with /api/ack.
"""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__, library
from . import log as logmod
from .lgtv import FirmwareBlocked, NotPaired, WrongYear
from .log import log
from .meter import (PANELS, MeterConfig, MeterError, SimulatedMeter, best_correction, comparison_corrections,
                    find_corrections, find_spotread, open_meter, probe)
from .patterns import SimPattern, StatePattern
from .report import build_report
from .targets import MODE_LABELS, TARGETS
from .tvdb import TVDatabase, user_dir
from .workflow import ACCURACY, ROOMS, STEPS, Session, Settings, Stopped, estimate_plan, restore

UI_DIR = Path(__file__).parent / "ui"
NO_SESSION = "Start a session first."
NEED_SESSION = {"/api/patch", "/api/apply", "/api/values", "/api/save", "/api/save_report", "/api/report", "/api/hdr_check",
                "/api/hgig_advice", "/api/lgtv/apply"}


def sessions_dir() -> Path:
    d = user_dir().parent / ("sessions-demo" if library.DEMO else "sessions")
    d.mkdir(parents=True, exist_ok=True)
    return d


class App:
    def __init__(self, simulate: bool = False, mac_patterns=None, list_displays=None):
        self.db = TVDatabase()
        self.simulate = simulate
        self.mac_patterns = mac_patterns          # callable(display_id) -> PatternOutput, on macOS
        self.list_displays = list_displays or (lambda: [])
        self.hdr_on = lambda display_id: any(d.get("id") == display_id and d.get("hdr_enabled")
                                             for d in self.list_displays())
        self.session: Session | None = None
        self.meter = None
        self.pattern = None
        self.job = {"state": "idle"}
        self.prompt = None
        self._prompt_ev = threading.Event()
        self.live = False
        self.live_data = None
        logmod.setup()
        self.lgtv = None          # LG network control (lgtv.LGTV) once connected
        self.lgtv_backup = None   # the TV's values from before Nitpick changed anything

    @property
    def simulate(self) -> bool:
        return library.DEMO

    @simulate.setter
    def simulate(self, on: bool):   # Demo Mode's TVs and sessions never mix with the real ones
        if bool(on) != library.DEMO:
            self.lgtv = self.lgtv_backup = None   # Demo Mode must never set a real TV
        library.DEMO = bool(on)

    # ------------------------------------------------------------------
    def info(self) -> dict:
        sp = find_spotread()
        return {
            "version": __version__, "simulate": self.simulate, "spotread": sp,
            "tvs": [dict(t, modes=p.modes(), display_tech=p.data.get("display_tech"))
                    for t in self.db.list() for p in [self.db.get(t["id"])]], "modes": MODE_LABELS,
            "accuracy": {k: {"label": v["label"], "budget_min": v["budget_min"], "steps": v["steps"]} for k, v in ACCURACY.items()},
            "rooms": {k: {"label": v["label"], "note": v["note"], "suggest_nits": v["suggest_nits"]} for k, v in ROOMS.items()},
            "displays": self.list_displays(), "steps": STEPS,
            "detected": self.detected(), "saved_sessions": self.saved_sessions(),
            "lgtv": {"host": self.lgtv.host, "model": self.lgtv.model} if self.lgtv else None,
            "verbose": logmod.verbose(),
            "my_tvs": library.summary(),
            "recognized": self.recognized(),
            # each panel type's correction for every model year the TV profiles cover (the window shows the one in use)
            "panels": [{**p, "by_year": {y: best_correction(p["id"], cors, y, p["brand"]) for y in range(2019, 2027)}}
                       for cors in [find_corrections()] for p in PANELS],
        }

    def saved_sessions(self, limit: int = 8) -> list[dict]:
        """Most recent saved/autosaved sessions, for 'continue where you left off'."""
        out = []
        for p in sorted(sessions_dir().glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True)[:limit]:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                st = d["settings"]
                name = self.db.raw.get(d["profile"], {}).get("name", d["profile"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            out.append({"name": p.name, "saved": p.stat().st_mtime, "tv_name": name, "year": d.get("year"),
                        "mode": st.get("mode"), "accuracy": st.get("accuracy"),
                        "steps_done": sorted({k.split(":")[0] for k in d.get("results", {})})})
        return out

    def recognized(self) -> dict | None:
        """The saved TV that is plugged in now (same EDID fingerprint) and its latest calibration, for a quick check."""
        tv = library.by_edid(self.detected())
        cals = (tv or {}).get("calibrations") or []
        if not cals:
            return None
        last = max(cals, key=lambda c: c["date"])
        return {"id": tv["id"], "name": tv["name"], "profile": tv.get("profile"), "year": tv.get("year"),
                "panel": tv.get("panel"), "lg_host": tv.get("lg_host"), "mode": last["mode"],
                "mode_label": last.get("mode_label"), "date": last["date"], "score": last.get("score_after"),
                "status": library.status(tv)}

    def detected(self) -> list[dict]:
        from .tvdetect import detect, pick_profile
        out = []
        for d in detect():
            d["profile"] = pick_profile(self.db, d["brand"], d["model_year"] or d["edid_year"])
            out.append(d)
        return out

    def probe_meter(self, body) -> dict:
        sp = find_spotread(body.get("spotread"))
        if not sp:
            return {"ok": False, "error": "spotread not found – install ArgyllCMS (brew install argyll-cms)."}
        return {"ok": True, "spotread": sp, **probe(sp)}

    def start_session(self, body, chained: bool = False) -> dict:
        if self.job.get("state") == "running" and not chained:  # it would keep measuring, and autosave into the new session
            raise RuntimeError("A measurement is running. Stop it first, then start the new session.")
        saved = None
        if body.get("resume"):  # continue a saved session: its TV, mode, targets, panel and name win over the form
            saved = json.loads((sessions_dir() / Path(body["resume"]).name).read_text(encoding="utf-8"))
            st, kept = saved["settings"], saved.get("app") or {}
            body = {**body, "tv_id": saved["profile"], "year": saved.get("year"), "mode": st["mode"],
                    "panel": st.get("panel"), "tv_name": kept.get("tv_name") or body.get("tv_name"),
                    "correction": kept.get("correction") if "app" in saved else body.get("correction"),
                    "accuracy": st.get("accuracy", "standard"), "nits": st.get("sdr_white_nits"),
                    "room": st.get("room", "dim"), "lux": st.get("ambient_lux"), "window_pct": st.get("window_pct", 18),
                    "patch_x": st.get("patch_x", 0.5), "patch_y": st.get("patch_y", 0.5),
                    "wb2_high": st.get("wb2_high", 0.8)}
        self.stop_live()
        if self.meter:
            self.meter.close()
        self.session_body = {k: v for k, v in body.items() if k != "resume"}
        tv_id, year, mode = body["tv_id"], body.get("year"), body["mode"]
        prof = self.db.get(tv_id, int(year) if year else None)
        if mode not in prof.modes():
            raise ValueError(f"{prof.name} has no '{mode}' mode")
        st = Settings(tv_id=tv_id, year=prof.year, mode=mode, accuracy=body.get("accuracy", "standard"),
                      sdr_white_nits=float(body["nits"]) if body.get("nits") else None,
                      window_pct=int(body.get("window_pct", 18)), room=body.get("room", "dim"),
                      ambient_lux=float(body["lux"]) if body.get("lux") not in (None, "") else None,
                      wb2_high=float(body.get("wb2_high", 0.8)), panel=body.get("panel") or None,
                      patch_x=_unit(body.get("patch_x", 0.5)), patch_y=_unit(body.get("patch_y", 0.5)))
        source = body.get("pattern_source") or prof.mode(mode).get("pattern_source", "mac")
        if not self.simulate and source in ("mac", "mac_hdr") and not (self.mac_patterns and body.get("display_id") is not None):
            # otherwise nothing is drawn and the meter reads whatever the TV shows (e.g. a mirrored Nitpick window)
            raise ValueError("No TV screen found. Connect the TV by HDMI as an extended display (not mirrored), "
                             "then start again.")
        hdr = TARGETS.get(prof.mode(mode).get("target") or "", TARGETS["sdr_movie"]).hdr or mode.startswith(("hdr", "dv", "hlg"))
        if not self.simulate and source in ("mac", "mac_hdr"):
            d = int(body["display_id"])
            if self.hdr_on(d) != hdr:   # the window asks first (hdr_wait); this is for other callers
                raise ValueError(f"Turn {'on' if hdr else 'off'} HDR for the TV in System Settings › Displays "
                                 f"(High Dynamic Range), then start again: {MODE_LABELS.get(mode, mode)} needs it "
                                 f"{'on' if hdr else 'off'}.")
        if self.simulate:
            from .virtualtv import VirtualTV
            tv = VirtualTV(hdr=hdr,
                           oled=prof.is_oled)
            self.meter, self.pattern = SimulatedMeter(tv), SimPattern(tv)
            self.sim_tv = tv
        else:
            corr = body.get("correction")
            if corr is None and st.panel:  # not chosen by hand: the panel type's correction, applied automatically
                corr = (best_correction(st.panel, find_corrections(), prof.year, prof.data.get("brand")) or {}).get("path")
            mc = MeterConfig(spotread=body.get("spotread"), port=int(body.get("port", 1)),
                             display_type=body.get("display_type") or None, correction=corr or None)
            self.correction = corr or None
            self.meter = open_meter(mc)
            if source == "pgenerator":
                from .patterns.pgenerator import PGenerator
                self.pattern = PGenerator(body["pgen_host"], int(body.get("pgen_port", 85)))
                pg_mode = {"dv_movie": "dovi", "dv_game": "dovi", "hlg": "hlg"}.get(mode, "hdr10" if mode.startswith("hdr") else "sdr")
                self.pattern.configure(pg_mode, max_mdl=int(body.get("max_mdl", 1000)))
            elif source in ("mac", "mac_hdr"):
                self.pattern = self.mac_patterns(int(body["display_id"]))
            elif source in ("usb_files", "external"):
                self.pattern = StatePattern(wait_for_user=True)
            else:
                raise ValueError(f"Unknown pattern source '{source}'")
        self.session = Session(prof, st, self.meter, self.pattern)
        self.session_started = time.strftime("%Y%m%d-%H%M%S")
        self.tv_name = (body.get("tv_name") or "").strip()   # "Den room": where the finished calibration is saved
        log.info("session: %s %s, %s, panel %s, accuracy %s, patterns from %s (display %s), correction %s, TV name %r",
                 prof.name, prof.year, mode, st.panel, st.accuracy, source, body.get("display_id"),
                 Path(getattr(self, "correction", None) or "none").name, self.tv_name)
        if saved:
            restore(self.session, saved)
            name = Path(body["resume"]).stem
            if name.startswith("autosave-"):  # keep autosaving into the same file
                self.session_started = name[len("autosave-"):]
        self.session.wait_user = self._wait_user
        self.session.app = {"tv_name": self.tv_name, "correction": getattr(self, "correction", None)}
        if saved and (saved.get("app") or {}).get("auto"):
            self.session.app["auto"] = saved["app"]["auto"]   # an automatic run that stopped: Resume carries on
        self.lgtv_backup = None   # back up again: this session may be another picture mode
        if not saved and self.tv_name:  # the TV still holds what My TVs saved for this mode
            known = library.last_settings(self.tv_name, mode)
            self.session.set_values({c: v for c, v in known.items() if c in self.session.controls})
        host = library.network(self.tv_name) if self.tv_name and not self.lgtv else None
        problem = None
        if host and prof.data.get("brand") == "LG" and not self.simulate:   # a TV Nitpick knows: connect by itself
            try:
                self.lgtv_connect(host, timeout=8)
                log.info("connected to the saved TV %r by itself", self.tv_name)
            except Exception as e:  # noqa: BLE001 – off, asleep or a new address: the person connects by hand
                self.lgtv = None
                log.warning("could not reach the saved TV %r (%s)", self.tv_name, e)
                problem = (str(e) if isinstance(e, NotPaired) else
                           f"Nitpick couldn't reach the TV over the network ({e}). Is it on? Its address may have changed.")
        self.tv_picture_mode, self.lgtv_problem = None, problem
        if self.lgtv and prof.data.get("brand") == "LG":  # start from what the TV really shows
            self.lgtv.year = prof.year
            try:   # the picture mode this calibration is for, before anything is read or backed up
                self.tv_picture_mode = self.lgtv.ensure_picture_mode(mode)
            except NotPaired as e:   # nothing can be read or set: say so, and don't pretend to be connected
                log.warning("LG: %s", e)
                self.lgtv, self.lgtv_problem = None, str(e)
            except Exception as e:  # noqa: BLE001 – the person picks it with the remote (setup checklist)
                log.warning("could not switch the TV's picture mode (%s)", e)
                self.lgtv_problem = f"Nitpick couldn't switch the TV's picture mode ({e}). Pick it with the remote."
        if self.lgtv and prof.data.get("brand") == "LG":
            try:
                self.lgtv_backup = self.lgtv.backup(self.session.controls, sessions_dir())
                self.session.set_values(self.lgtv.read(self.session.controls))
            except WrongYear:   # every multipoint value would land on the wrong point: say so, start nothing
                self.meter.close()
                self.session = self.meter = None
                raise
            except Exception as e:  # noqa: BLE001 – TV asleep or off the network: the remote still works
                log.warning("could not read the LG TV (%s); starting from the saved values", e)
        if not self.simulate and st.panel:  # the meter check's A/B: the chosen correction against the alternatives
            self.session.ab_corrections = comparison_corrections(st.panel, self.correction, find_corrections(),
                                                                 prof.year, prof.data.get("brand"))
        if self.simulate:
            self.session.acc = dict(self.session.acc, settle=0.05, warmup_min=0)
        self.source = source
        if source in ("usb_files", "external"):
            from .patternfiles import canonical_patches
            fmt = {"dv_movie": "dv", "dv_game": "dv", "hlg": "hlg", "hdr10plus_movie": "hdr10plus",
                   "hdr10plus_game": "hdr10plus"}.get(mode, "hdr10" if mode.startswith("hdr") else "sdr")
            man = {}
            mdir = Path(body.get("pattern_dir") or (Path.home() / "Movies" / "Nitpick Patterns")) / fmt.upper()
            if (mdir / "manifest.json").exists():
                man = json.loads((mdir / "manifest.json").read_text(encoding="utf-8"))
            self.session.set_file_patterns(canonical_patches("hdr10" if fmt == "hdr10plus" else fmt, st.accuracy), man)
        if isinstance(self.pattern, StatePattern) and self.pattern.wait_for_user:
            orig = self.pattern.show

            def show(*a, **kw):
                p = kw.get("patch")
                if p is not None:
                    self.prompt = self.usb_prompt(p)
                orig(*a, **kw)
                self.prompt = None
            self.pattern.show = show
        return self.session_state()

    STEP_FOLDER = {"adjust": "03", "levels": "04", "wb2": "05", "eotf": "06", "wbmp": "07", "cms": "08",
                   "gaming": "09", "baseline": "02", "verify": "02", "uniformity": "02"}

    def usb_prompt(self, p) -> dict:
        man = getattr(self.session, "file_manifest", {}) or {}
        locs = (man.get("locations") or {}).get(p.pid, [])
        pref = self.STEP_FOLDER.get(self.job.get("step"), "")
        loc = next((l for l in locs if l.startswith(pref)), locs[0] if locs else None)
        if loc:
            folder, name = loc.split("/", 1)
            msg = f"On the TV's USB player open “Nitpick Patterns › {man.get('format', '').upper()} › {folder}” and play “{name}”."
        else:
            f = (man.get("files", {}).get(p.pid, {}) or {}).get("file")
            msg = f"Play the pattern “{p.label}”" + (f" (file {f})" if f else "") + " on the TV."
        return {"kind": "patch", "message": msg, "pid": p.pid, "label": p.label, "location": loc,
                "detail": "Wait until the patch fills the window, then press Playing – measure."}

    def sim_apply(self, values: dict):
        """Simulator only: play the part of the person holding the remote."""
        tv = getattr(self, "sim_tv", None)
        if tv is None or not self.simulate:
            return
        for cid, v in values.items():
            if cid in tv.controls:
                tv.set(cid, int(v))

    def session_state(self) -> dict:
        s = self.session
        if not s:
            return {"active": False}
        return {"active": True, "started": self.session_started, "settings": asdict(s.s), "profile": s.profile.to_dict(), "target": s.target.to_dict(),
                "steps": s.available_steps(), "checklist": s.setup_checklist(), "room": s.room_info(),
                "estimate": {k: estimate_plan(s, k) for k in ACCURACY}, "wbmp_points": s.wbmp_points(),
                "cms_colors": s.cms_colors(), "Lw": s.Lw, "Lb": s.Lb, "hdr_peak": s.hdr_peak,
                "controls": [{**c.to_dict(), "value": s.values[c.cid]} for c in s.controls.values()],
                "history": s.history[-50:], "snapshots": list(s.snapshots.keys()),
                "results": {k: v for k, v in s.results.items()}, "results_rev": len(s.history) * 1000 + len(s.results)
                + sum(len(str(v.get("metric"))) for v in s.results.values() if isinstance(v, dict)),
                "pattern": getattr(self.pattern, "current", None), "meter": getattr(self.meter, "name", None),
                "lgtv": {"host": self.lgtv.host, "model": self.lgtv.model, "backup": bool(self.lgtv_backup),
                         "picture_mode": getattr(self, "tv_picture_mode", None)} if self.lgtv else None,
                "lgtv_problem": getattr(self, "lgtv_problem", None),
                "auto_resume": self._resume_label(),
                "lg_host": library.network(self.tv_name) if getattr(self, "tv_name", "") else None,
                "lg_blocked": library.network_blocked(getattr(self, "tv_name", ""))}

    # -- prompts ---------------------------------------------------------
    def _wait_user(self, message: str):
        self._prompt_ev.clear()
        self.prompt = {"kind": "confirm", "message": message}
        self._prompt_ev.wait()
        self.prompt = None

    def ack(self):
        self._prompt_ev.set()
        if isinstance(self.pattern, StatePattern):
            self.pattern.acknowledge()

    def set_patch(self, body) -> dict:
        """Move or resize the measuring patch on the TV (to where the meter sits), and show it there."""
        s = self.session
        if "window_pct" in body:
            s.s.window_pct = int(min(100, max(2, int(body["window_pct"]))))
        half = min(s.s.window_pct, 100) ** 0.5 / 20   # half the patch's side, as a share of the screen
        x, y = (body.get("x", s.s.patch_x), body.get("y", s.s.patch_y))
        s.s.patch_x, s.s.patch_y = (min(1 - half, max(half, float(v))) if half < 0.5 else 0.5 for v in (x, y))
        if body.get("preview") and self.job.get("state") != "running":   # white, so the meter can be put on it
            from .targets import gray
            s.show(gray(1.0 if not s.target.hdr else 0.58, s.s.bits))
        self.session_body.update(window_pct=s.s.window_pct, patch_x=s.s.patch_x, patch_y=s.s.patch_y)   # HDR follows
        return {"window_pct": s.s.window_pct, "x": s.s.patch_x, "y": s.s.patch_y}

    def hdr_wait(self, display_id: int, on: bool) -> dict:
        """Ask the person to switch HDR on or off for the TV (System Settings › Displays) and see when they have.
        Called again and again while waiting: the prompt (and its own sound) appears once and goes when it's done."""
        ok = self.simulate or self.hdr_on(display_id) == on
        asking = bool(self.prompt and self.prompt.get("kind") == "hdr")
        if ok and asking:
            self.prompt = None
            log.info("HDR is %s for the TV – carrying on", "on" if on else "off")
        elif not ok and not asking:
            name = next((d["name"] for d in self.list_displays() if d.get("id") == display_id), "the TV")
            self.prompt = {"kind": "hdr", "on": on, "message": f"Turn {'on' if on else 'off'} HDR for {name}: System "
                           f"Settings › Displays › {name} › High Dynamic Range. Nitpick sees it by itself and carries on."}
        return {"ok": ok}

    def export_summary(self, tv_id: str) -> dict:
        """The TV's summary page and its CSV, saved to the Downloads folder."""
        from . import summary
        tv = next(t for t in library.load()["tvs"] if t["id"] == tv_id)
        folder = Path.home() / "Downloads"
        folder.mkdir(exist_ok=True)
        name = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in tv["name"]).strip() or "TV"
        stem = folder / f"Nitpick {name} {time.strftime('%Y-%m-%d')}"
        page, sheet = stem.with_suffix(".html"), stem.with_suffix(".csv")
        page.write_text(summary.to_html(tv, sessions_dir()), encoding="utf-8")
        sheet.write_text(summary.to_csv(tv, sessions_dir()), encoding="utf-8")
        return {"page": str(page), "csv": str(sheet)}

    def end_session(self, stop: bool = False):
        """Leave the calibration: back to the start screen. Finished steps stay in the autosave. With stop, a running
        step is stopped first (Home always works); without, it is refused."""
        if self.job.get("state") == "running":
            if not stop:
                raise RuntimeError("A measurement is running. Stop it first.")
            self.stop_job()
            end = time.monotonic() + 15   # a reading in progress ends within a few seconds
            while self.job.get("state") == "running" and time.monotonic() < end:
                time.sleep(0.1)
            if self.job.get("state") == "running":
                raise RuntimeError("The measurement is still stopping – try again in a moment.")
        self.stop_live()
        if self.session:
            self.session.stop_flag.set()
        if self.meter and hasattr(self.meter, "close"):
            self.meter.close()   # stops spotread so the meter is free next time
        self.session = self.meter = None
        self.job, self.prompt = {"state": "idle"}, None

    # -- jobs --------------------------------------------------------------
    skip_warmup = False   # the person says the TV has been on for a while

    def run_job(self, step: str, key=None):
        if self.job.get("state") == "running":
            raise RuntimeError("A measurement is already running")
        s = self.session
        if not s:
            raise RuntimeError(NO_SESSION)
        if step == "auto" and not (self.lgtv and s.profile.data.get("brand") == "LG"):
            raise RuntimeError("The automatic run needs an LG TV connected over the network (equipment step).")
        keys = {"cms": s.cms_colors(), "wbmp": [f"{p:g}" for p in s.wbmp_points()]}.get(step)
        if keys and key is not None and f"{key}" not in keys and f"{key}".rstrip("0").rstrip(".") not in keys:
            raise ValueError(f"{step} has no {key!r} on this TV: choose one of {', '.join(keys)}")
        self.stop_live()
        s.stop_flag.clear()
        self.job = {"state": "running", "step": step, "key": key, "progress": None, "t0": time.time()}

        def progress(*a):
            if len(a) == 3:
                i, n, p = a
                self.job["progress"] = {"i": i, "n": n, "label": p.label,
                                        "eta_s": (time.time() - self.job["t0"]) / max(i, 1) * (n - i)}
            else:
                self.job["progress"] = {"series": [(t, y) for t, y in a[0][-60:]]}

        log.info("step %s%s started", step, f" ({key})" if key is not None else "")

        def work():
            nonlocal s
            try:
                if step == "auto" and key == "then_hdr":
                    res = self.auto_sdr_then_hdr()
                    s = self.session   # the HDR session: saved to My TVs below
                elif step == "auto" and key == "fix":
                    res = self.auto_fix_checklist()
                elif step == "auto" and key == "resume":
                    if not s.app.get("auto"):
                        raise RuntimeError("There is no stopped automatic run to resume.")
                    res = self.auto_calibrate(resume=True)
                else:
                    res = self.auto_calibrate(progress) if step == "auto" else s.run_step(step, key, progress=progress)
                log.info("step %s finished in %.1f s: metric %s, passed %s", step, time.time() - self.job["t0"],
                         res.get("metric") if isinstance(res, dict) else None,
                         res.get("passed") if isinstance(res, dict) else None)
                try:  # long runs: keep every finished step on disk in case the Mac or meter dies later
                    s.save(str(sessions_dir() / f"autosave-{self.session_started}.json"))
                except Exception:  # noqa: BLE001
                    log.exception("autosave failed")
                saved = None
                if step in ("verify", "auto"):  # finished: file it under the TV's name with every setting
                    try:
                        saved = self.save_to_library()
                    except Exception:  # noqa: BLE001  – the calibration itself is done; don't fail it
                        log.exception("saving to My TVs failed")
                self.job.update(state="done", result=_jsonable(res), saved_to=saved)  # last: callers see it all
            except Stopped:
                log.info("step %s stopped by the person", step)
                self.job.update(state="stopped")
            except (MeterError, Exception) as e:  # noqa: BLE001
                # stop right here and keep the evidence: the log has the traceback, the zip everything else
                log.exception("step %s failed: %s", step, e)
                diag = None
                try:
                    diag = str(self.diagnostics())
                except Exception:  # noqa: BLE001
                    log.exception("could not save diagnostics")
                self.job.update(state="error", error=str(e), trace=traceback.format_exc()[-2000:], diagnostics=diag)
        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def save_to_library(self) -> str:
        s = self.session
        rep = sessions_dir() / f"report-{self.session_started}-{s.s.mode}.html"
        rep.write_text(build_report(s), encoding="utf-8")
        brand = s.profile.data.get("brand")
        same = [d for d in self.detected() if d.get("brand") == brand]   # the TV on the HDMI cable
        model = self.lgtv.model if self.lgtv else next((d["name"] for d in same if d.get("name")), None)
        tv = library.record(s, self.tv_name, model=model, report=str(rep),
                            correction=Path(self.correction).name if getattr(self, "correction", None) else None,
                            edid_id=same[0].get("edid_id") if len(same) == 1 else None)
        log.info("saved the %s calibration to My TVs as %r", s.s.mode, tv["name"])
        return tv["name"]

    # -- one run, no clicks: LG over the network ------------------------------------
    AUTO_ROUNDS = 5        # measure → set → measure, at most this often per step, point or color
    AUTO_PATIENCE = 2      # rounds in a row without improvement before giving up (a step may change approach once)
    AUTO_LIVE_READS = 8    # the live brightness & white step

    def auto_fix_checklist(self) -> dict:
        """After a (quick) final check: fix only what it found, each with the step that fixes it, then check again."""
        s = self.session
        last = s.results.get("verify") or {}
        if not last.get("checklist"):
            raise RuntimeError("Run the final check first.")
        parts = []
        for item in last["checklist"]:
            fx = item.get("fix")
            if fx and fx["step"] in ("wbmp", "cms") and fx.get("key") is None:
                continue   # no single point or color to fix
            if item["status"] != "reference" and fx and (fx["step"], fx.get("key")) not in parts:
                parts.append((fx["step"], fx.get("key")))
        return self.auto_calibrate(parts=parts + [("verify", None)], phase="Fix")

    def auto_calibrate(self, progress=None, phase: str = "", parts=None, resume: bool = False) -> dict:
        """Every measuring step of this accuracy level in one run, setting each suggestion on the TV and measuring
        again, then the final check. Each step, point and color keeps its best result: a change that doesn't
        help is put back. Needs the LG connection; the setup checklist and meter check stay with the person."""
        s = self.session
        names = dict(STEPS)
        # before measuring anything: the TV must accept changes, in the picture mode this calibration is for
        # (otherwise a Game run would measure, and change, the Movie picture mode)
        self.job["progress"] = {"i": 0, "n": 1, "label": "Checking the TV's connection and picture mode", "eta_s": 0}
        self.tv_picture_mode = self.lgtv.ensure_picture_mode(s.s.mode)
        ok = {x["id"] for x in s.available_steps() if x["available"]}
        if parts is None:   # the whole accuracy level
            if s.target.hdr and getattr(self, "source", None) in ("mac", "mac_hdr"):
                self.job["progress"] = {"i": 0, "n": 1, "label": "Checking the Mac's HDR signal", "eta_s": 0}
                check = s.hdr_signal_check()   # four readings: does the Mac send HDR the way the standard says?
                if not check.get("ok"):
                    raise RuntimeError(f"HDR stopped before changing anything: {check.get('message')}")
            parts = []
            continued = bool(s.snapshots.get("baseline"))   # a continued session: its "before" is already measured
            for step in s.acc["steps"]:
                skip = (continued and step in ("warmup", "baseline")) or (step == "warmup" and self.skip_warmup)
                if step in ok and not skip:
                    keys = ([f"{p:g}" for p in s.wbmp_points()] if step == "wbmp" else s.cms_colors() if step == "cms"
                            else [None])
                    parts += [(step, k) for k in keys]
        plan = s.app.get("auto") if resume else None
        if plan:   # carry on where the last run stopped: what it finished stays as it is
            parts, report, done0 = [tuple(p) for p in plan["parts"][plan["done"]:]], list(plan.get("report", [])), plan["done"]
            all_parts = [tuple(p) for p in plan["parts"]]
        else:
            report, done0, all_parts = [], 0, list(parts)
            s.app["auto"] = {"parts": [list(p) for p in all_parts], "done": 0, "phase": phase, "report": []}
        t0, res = time.time(), {}
        for i, (step, key) in enumerate(parts, start=done0):
            if s.stop_flag.is_set():
                raise Stopped()
            name = (f"{phase}: " if phase else "") + names.get(step, step) + (f" – {key}{'%' if step == 'wbmp' else ''}" if key else "")
            self.job["progress"] = {"i": i, "n": len(all_parts), "label": name,
                                    "eta_s": (time.time() - t0) / max(i - done0, 1) * (len(all_parts) - i)}
            def inner(*a, name=name):
                if len(a) == 3:   # a sweep: patch i of n
                    self.job["progress"].update(label=f"{name}: {a[2].label}", sub={"i": a[0], "n": a[1]})
                elif a and a[0]:   # warm-up: the readings so far
                    ys = [y for _, y in a[0][-s.WARM_STEADY:]]
                    change = (max(ys) - min(ys)) / max(sum(ys) / len(ys), 1e-6) * 100
                    left = max(0.0, s.acc["warmup_min"] * 60 - (a[0][-1][0] - a[0][0][0]))
                    self.job["progress"].update(label=f"{name}: brightness moving {change:.1f}% – done when under 0.5% "
                                                      f"for a minute", sub={"i": a[0][-1][0] - a[0][0][0],
                                                                            "n": s.acc["warmup_min"] * 60, "secs": True},
                                                eta_s=left)
            log.info("auto: %s", name)
            if step in ("warmup", "baseline", "verify"):
                res = s.run_step(step, None, progress=inner)
            elif step == "adjust":
                report.append(self._auto_live())
            else:
                report.append(self._auto_fix(step, key))
            s.app["auto"].update(done=i + 1, report=_jsonable(report))   # a Resume starts after this
            try:
                s.save(str(sessions_dir() / f"autosave-{self.session_started}.json"))
            except Exception:  # noqa: BLE001
                log.exception("autosave failed")
        s.app.pop("auto", None)   # finished: nothing to resume
        if not res:   # resumed after the final check had already run
            res = dict(s.results.get("verify") or {})
        res["auto"] = report
        return res

    HDR_AFTER = {"sdr_movie": "hdr10_movie", "sdr_game": "hdr10_game"}

    def auto_sdr_then_hdr(self) -> dict:
        """The automatic SDR run, saved to My TVs, then the person turns on HDR for the TV on the Mac (Nitpick asks, sees
        it and carries on; the TV changes to its HDR picture mode), and the same run in HDR10."""
        hdr_mode = self.HDR_AFTER.get(self.session.s.mode)
        if not hdr_mode or hdr_mode not in self.session.profile.modes():
            raise RuntimeError("There is no HDR10 mode to follow this one.")
        sdr = self.auto_calibrate(phase="SDR")
        sdr_saved = self.save_to_library()
        body = dict(self.session_body, mode=hdr_mode, pattern_source="mac", nits=None)   # an 18 % SDR patch becomes 10 %
        display = body.get("display_id")
        self.job["progress"] = {"i": 0, "n": 1, "label": "SDR is saved. Waiting for HDR to be turned on for the TV…",
                                "eta_s": 0}
        if not self.simulate:
            if display is None:
                raise RuntimeError(f"SDR is done and saved as {sdr_saved!r}. HDR needs the TV as a screen of this Mac.")
            while not self.hdr_wait(int(display), True)["ok"]:   # the person switches it; Nitpick sees it
                if self.session.stop_flag.is_set():
                    self.prompt = None
                    raise Stopped()
                time.sleep(0.5)
            time.sleep(3)   # the TV changes to its HDR picture mode
            self.job["progress"] = {"i": 0, "n": 1, "label": "✓ HDR is on for the TV – carrying on", "eta_s": 0}
        sdr_state = (self.session, self.meter, self.pattern, self.session_started, self.session_body, self.source)
        try:
            self.start_session(body, chained=True)
            if self.lgtv and not self.simulate:
                log.info("auto: the TV now shows picture mode %r", self.lgtv.read_settings(["pictureMode"]).get("pictureMode"))
            try:
                res = self.auto_calibrate(phase="HDR10")   # checks the Mac's HDR signal first
            except RuntimeError as e:
                raise RuntimeError(f"SDR is done and saved as {sdr_saved!r}. {e} Turn HDR back off for the TV "
                                   "before the next SDR calibration.") from None
        except BaseException:   # HDR didn't work out: back to the finished SDR session, not a half-made HDR one
            if self.meter is not sdr_state[1] and hasattr(self.meter, "close"):
                self.meter.close()
            (self.session, self.meter, self.pattern, self.session_started, self.session_body, self.source) = sdr_state
            self.session.stop_flag.clear()
            raise
        res["sdr"] = {"summary": sdr.get("summary"), "scores": sdr.get("scores"), "saved_to": sdr_saved}
        res["hdr_left_on"] = not self.simulate   # the window says to switch it off before SDR again
        return res

    def _resume_label(self) -> dict | None:
        plan = (self.session.app if self.session else {}).get("auto")
        if not plan or plan["done"] >= len(plan["parts"]):
            return None
        step, key = plan["parts"][plan["done"]]
        name = dict(STEPS).get(step, step) + (f" – {key}{'%' if step == 'wbmp' else ''}" if key else "")
        return {"at": name, "done": plan["done"], "total": len(plan["parts"])}

    def _auto_fix(self, step: str, key) -> dict:
        s, best, rounds, res, stale = self.session, None, 0, {}, 0
        while rounds < self.AUTO_ROUNDS:
            rounds += 1
            res = s.run_step(step, key)
            metric = res.get("metric")
            if best is not None and not res.get("passed") and (metric is None or metric > best[0] - max(0.1, 0.05 * best[0])):
                stale += 1   # that change didn't help (or by less than a meter's repeat error)
                if stale >= self.AUTO_PATIENCE:
                    break
            else:
                best, stale = ((metric, dict(s.values)) if metric is not None else best), 0
            moves = (res.get("suggestion") or {}).get("moves") or []
            if res.get("passed") or metric is None or not any(self.lgtv.settable(m["cid"]) for m in moves) \
                    or rounds == self.AUTO_ROUNDS:
                break
            self.lgtv_apply(step, moves, key)
        kept_best = False
        if best and s.values != best[1]:   # the last change made it worse: put the best values back
            back = {c: v for c, v in best[1].items() if s.values.get(c) != v and self.lgtv.settable(c)}
            self.lgtv.write(back)
            s.set_values(back)
            self.sim_apply(back)
            kept_best = True
        moves = (res.get("suggestion") or {}).get("moves") or []
        return {"step": step, "key": key, "rounds": rounds, "metric": best[0] if best else res.get("metric"),
                "passed": bool(res.get("passed")),   # a passing result is never put back
                "kept_best": kept_best,
                "by_hand": [m["text"] for m in moves if not res.get("passed") and not self.lgtv.settable(m["cid"])]}

    def _auto_live(self) -> dict:
        """The live brightness & white step on the TV: red, green and blue gains (and the white level when a nits
        target is set). It doesn't learn how this TV reacts, so it keeps the best reading it got: two changes in a
        row that don't help, and the best values go back. The 2-point and multipoint steps after it refine."""
        s, best, stale, out, n = self.session, None, 0, {}, 0

        def score(o):   # white error, plus the brightness miss when there is a target (3 % counts like ΔE 1)
            return o["de_white"] + (abs(o["lum_err_pct"]) / 3 if o.get("lum_err_pct") is not None else 0)
        for n in range(1, self.AUTO_LIVE_READS + 1):
            time.sleep(max(1.0, s.acc["settle"]))   # let the TV settle after the last change
            out = s.adjust_read()
            if best is not None and not out.get("ready") and score(out) > best[0] - max(0.1, 0.05 * best[0]):
                stale += 1
                if stale >= self.AUTO_PATIENCE:
                    break
            else:
                best, stale = (score(out), dict(s.values), out), 0
            moves = [m for m in out.get("moves", []) if self.lgtv.settable(m["cid"])]
            if out.get("ready") or not moves or n == self.AUTO_LIVE_READS:
                break
            self.lgtv_apply("adjust", moves)
        kept_best = bool(best) and s.values != best[1]
        if kept_best:   # the last changes made it worse: put the best values back
            back = {c: v for c, v in best[1].items() if s.values.get(c) != v and self.lgtv.settable(c)}
            self.lgtv.write(back)
            s.set_values(back)
            self.sim_apply(back)
            out = best[2]
        return {"step": "adjust", "key": None, "rounds": n, "metric": out.get("de_white"),
                "passed": bool(out.get("ready")), "kept_best": kept_best, "by_hand": []}

    # -- LG network control ----------------------------------------------------
    def lgtv_connect(self, host: str, tv_name: str = "", timeout: float = 60) -> dict:
        from .lgtv import LGTV
        s = self.session
        year = s.profile.year if s else None
        tv = LGTV(host.strip(), year, user_dir().parent / "lgtv.sqlite", timeout=timeout)
        name = (tv_name or getattr(self, "tv_name", "") or "").strip()
        try:
            info = tv.connect()          # first time: the TV asks to allow the connection
        except FirmwareBlocked as e:
            library.remember_network(name, tv.host, blocked=str(e))
            raise
        self.lgtv, self.lgtv_problem = tv, None
        from .tvdetect import panel_from_model, year_from_model
        out = {"host": tv.host, "model": info["model"], "model_year": year_from_model("LG", info["model"]),
               "panel": panel_from_model("LG", info["model"])}   # exact, where the HDMI data only has a build year
        try:
            library.remember_network(name, tv.host, info["model"])   # next time it connects by itself
        except Exception:  # noqa: BLE001 – a convenience: never fail the connection for it
            log.exception("could not remember the TV's network address")
        if s and s.profile.data.get("brand") == "LG":
            self.lgtv_backup = tv.backup(s.controls, sessions_dir())
            got = tv.read(s.controls)
            s.set_values(got)
            out.update(read=len(got), backup=str(self.lgtv_backup))
        return out

    def lgtv_apply(self, step: str, moves: list, key=None) -> dict:
        """Set the suggested values on the TV, then record them as applied (the same as pressing the remote)."""
        if not self.lgtv:
            raise RuntimeError("Not connected to the TV – connect in the equipment step first.")
        s = self.session
        if self.lgtv_backup is None:
            self.lgtv_backup = self.lgtv.backup(s.controls, sessions_dir())
        by_hand = [m for m in moves if not self.lgtv.settable(m["cid"])]   # e.g. Gamma: a named choice
        moves = [m for m in moves if self.lgtv.settable(m["cid"])]
        values = {m["cid"]: int(m["to"]) for m in moves}
        try:
            self.lgtv.write(values)
        except Exception:  # noqa: BLE001 – e.g. the TV dropped off the network: it may have taken some of them
            try:
                s.set_values(self.lgtv.read(s.controls))
            except Exception as e:  # noqa: BLE001
                log.warning("could not read the LG TV back after a failed change (%s)", e)
            raise
        if step == "adjust":
            s.set_values(values)
        else:
            s.apply(step, moves, key)
        self.sim_apply(values)
        return {"set": values, "by_hand": [m["text"] for m in by_hand]}

    def lgtv_restore(self) -> dict:
        if not self.lgtv:
            raise RuntimeError("Not connected to the TV – connect in the equipment step first.")
        backup = self._first_backup() or self.lgtv_backup
        if not backup:
            raise RuntimeError("Nothing to restore: there is no backup of the picture mode the TV shows now.")
        self.lgtv.restore(backup)   # raises if the TV now shows another picture mode
        if self.session:
            self.session.set_values(self.lgtv.read(self.session.controls))
        return {"restored": str(backup)}

    def _first_backup(self) -> Path | None:
        """The oldest backup of this TV model in the picture mode it shows now: what it had before Nitpick ever
        changed it. Later backups (one per session) already hold calibrated values."""
        mode = self.lgtv.read_settings(["pictureMode"]).get("pictureMode")
        for p in sorted(sessions_dir().glob("lgtv-backup-*.json")):   # the names start with the date
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if mode and d.get("model") == self.lgtv.model and (d.get("settings") or {}).get("pictureMode") == mode:
                return p
        return None

    def diagnostics(self) -> Path:
        """One zip to send when something goes wrong: log, session, the meter's raw output, screens, corrections,
        the last error. Home folder and account name are replaced, so it can be shared."""
        import platform
        import zipfile
        scrub, home = logmod.scrub, str(Path.home())
        about = {"nitpick": __version__, "macos": platform.mac_ver()[0], "machine": platform.machine(),
                 "python": platform.python_version(), "simulate": self.simulate, "spotread": find_spotread(),
                 "correction": getattr(self, "correction", None), "source": getattr(self, "source", None),
                 "job": {k: v for k, v in self.job.items() if k != "result"}, "prompt": self.prompt}
        parts = {"about.json": about, "displays.json": self.list_displays(), "corrections.json": find_corrections()}
        if self.session:
            parts["session.json"] = self.session.to_dict()
        t = getattr(self.meter, "transcript", None)
        text = {"meter-transcript.txt": "\n----\n".join(t) if t else "(no spotread output recorded)",
                "recent-log.txt": "\n".join(logmod.RECENT)}
        log = Path(home) / "Library" / "Logs" / "Nitpick.log"
        if log.exists():
            text["Nitpick.log"] = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:])
        out = sessions_dir() / time.strftime("diagnostics-%Y%m%d-%H%M%S.zip")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, obj in parts.items():
                z.writestr(name, scrub(json.dumps(_jsonable(obj), indent=1)))
            for name, body in text.items():
                z.writestr(name, scrub(body))
        return out

    def stop_job(self):
        """Stop: end the running step, including one waiting for the person (move the meter, play a file)."""
        if self.session:
            self.session.stop_flag.set()
        if getattr(self.meter, "cancel", None):
            self.meter.cancel.set()   # don't wait out a reading that hangs
        self.stop_live()
        self._prompt_ev.set()
        if isinstance(self.pattern, StatePattern):
            self.pattern.acknowledge()

    def start_live(self):
        if self.live:
            return
        if not self.session:
            raise RuntimeError(NO_SESSION)
        self.session.stop_flag.clear()  # a Stop pressed earlier must not end this new run
        self.live = True

        def loop():
            while self.live:
                t0 = time.time()
                try:
                    self.live_data = _jsonable(self.session.adjust_read())
                    time.sleep(max(0.0, 0.25 - (time.time() - t0)))   # the demo meter answers instantly
                except Exception as e:  # noqa: BLE001
                    self.live_data = {"error": str(e)}
                    time.sleep(1)
        threading.Thread(target=loop, daemon=True).start()

    def stop_live(self):
        self.live = False


def _unit(v) -> float:
    return min(1.0, max(0.0, float(v)))


def _clean(o):
    import math
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def _jsonable(o):
    """Strict JSON for browsers: numpy → Python, NaN/inf → null."""
    raw = json.loads(json.dumps(o, default=lambda x: x.item() if hasattr(x, "item") else (x.tolist() if hasattr(x, "tolist") else str(x))))
    return _clean(raw)


def make_handler(app: App, token: str | None = None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _authorized(self) -> bool:
            """Require the secret from the launch link once, then the SameSite cookie it sets."""
            if token is None:
                return True
            from urllib.parse import parse_qs
            q = parse_qs(urlparse(self.path).query)
            if q.get("t", [None])[0] == token:
                self._set_cookie = True
                return True
            return f"nitpick_t={token}" in (self.headers.get("Cookie") or "")

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else (json.dumps(_jsonable(body), allow_nan=False) if ctype == "application/json" else body).encode()
            self.send_response(code)
            if getattr(self, "_set_cookie", False) and token:
                self.send_header("Set-Cookie", f"nitpick_t={token}; Path=/; SameSite=Strict; HttpOnly")
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "json" in ctype else ""))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        def do_GET(self):
            path = urlparse(self.path).path
            t0 = time.time()
            if not self._authorized():
                return self._send(403, b"Open Nitpick from its app window.", "text/plain")
            try:
                if path in ("/", "/index.html"):
                    return self._send(200, (UI_DIR / "index.html").read_bytes(), "text/html")
                if path == "/api/info":
                    return self._send(200, app.info())
                if path == "/api/state":
                    return self._send(200, app.session_state())
                if path == "/api/job":
                    return self._send(200, {**app.job, "prompt": app.prompt, "live": app.live_data if app.live else None,
                                            "pattern": getattr(app.pattern, "current", None),
                                            "now": time.time(),   # with t0 and last_read: elapsed and "last reading … ago"
                                            "last_read": getattr(app.session, "last_read_t", None)})
                if path == "/api/log":
                    from urllib.parse import parse_qs
                    q = parse_qs(urlparse(self.path).query)
                    return self._send(200, {"verbose": logmod.verbose(), "lines": logmod.recent(
                        int(q.get("lines", ["200"])[0]), q.get("problems", ["0"])[0] == "1")})
                if path == "/api/tvs":
                    return self._send(200, {"tvs": library.summary()})
                if path == "/api/tvs/summary":   # the page; ?csv=1 for the spreadsheet
                    from urllib.parse import parse_qs
                    from . import summary
                    q = parse_qs(urlparse(self.path).query)
                    tv = next(t for t in library.load()["tvs"] if t["id"] == q["id"][0])
                    if q.get("csv"):
                        return self._send(200, summary.to_csv(tv, sessions_dir()).encode(), "text/csv")
                    return self._send(200, summary.to_html(tv, sessions_dir()), "text/html")
                if path == "/api/report":
                    if not app.session:
                        raise RuntimeError(NO_SESSION)
                    return self._send(200, build_report(app.session), "text/html")
                return self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                log.exception("%s %s failed", self.command, path)  # → Nitpick.log and the recent-lines ring
                return self._send(500, {"error": str(e), "trace": traceback.format_exc()[-2000:]})
            finally:
                if path not in ("/api/job", "/api/state"):  # the window polls these twice a second
                    log.debug("GET %s %.0f ms", path, (time.time() - t0) * 1000)

        def do_POST(self):
            path = urlparse(self.path).path
            if not self._authorized():
                return self._send(403, {"error": "not authorized"})
            try:
                b = self._body()
                s = app.session
                if s is None and path in NEED_SESSION:
                    raise RuntimeError(NO_SESSION)
                if path == "/api/probe":
                    return self._send(200, app.probe_meter(b))
                if path == "/api/session":
                    return self._send(200, app.start_session(b))
                if path == "/api/run":
                    app.skip_warmup = bool(b.get("skip_warmup"))
                    return self._send(200, app.run_job(b["step"], b.get("key")))
                if path == "/api/live":
                    (app.start_live() if b.get("on") else app.stop_live())
                    return self._send(200, {"live": app.live})
                if path == "/api/apply":
                    s.apply(b["step"], b["moves"], b.get("key"))
                    app.sim_apply({m["cid"]: m["to"] for m in b["moves"]})
                    return self._send(200, {"ok": True})
                if path == "/api/values":
                    s.set_values(b["values"])
                    app.sim_apply(b["values"])
                    return self._send(200, {"ok": True})
                if path == "/api/tvs/rename":
                    return self._send(200, library.rename(b["id"], b["name"]))
                if path == "/api/tvs/delete":
                    library.delete(b["id"])
                    return self._send(200, {"ok": True})
                if path == "/api/verbose":
                    logmod.set_verbose(bool(b.get("on")))
                    return self._send(200, {"verbose": logmod.verbose()})
                if path == "/api/lgtv/connect":
                    try:
                        return self._send(200, app.lgtv_connect(b["host"], b.get("tv_name", "")))
                    except FirmwareBlocked as e:   # not a failure to fix: the TV's firmware decides
                        return self._send(200, {"blocked": str(e)})
                if path == "/api/lgtv/apply":
                    return self._send(200, app.lgtv_apply(b["step"], b["moves"], b.get("key")))
                if path == "/api/lgtv/restore":
                    return self._send(200, app.lgtv_restore())
                if path == "/api/diagnostics":
                    return self._send(200, {"saved": str(app.diagnostics())})
                if path == "/api/patch":
                    return self._send(200, app.set_patch(b))
                if path == "/api/hdr":
                    return self._send(200, app.hdr_wait(int(b["display_id"]), bool(b.get("on"))))
                if path == "/api/tvs/export":
                    return self._send(200, app.export_summary(b["id"]))
                if path == "/api/session/end":
                    app.end_session(stop=bool(b.get("stop")))
                    return self._send(200, {"ok": True})
                if path == "/api/stop":
                    app.stop_job()
                    return self._send(200, {"ok": True})
                if path == "/api/ack":
                    app.ack()
                    return self._send(200, {"ok": True})
                if path == "/api/hdr_check":
                    s.stop_flag.clear()
                    return self._send(200, s.hdr_signal_check())
                if path == "/api/save":
                    name = b.get("name") or time.strftime("session-%Y%m%d-%H%M%S")
                    p = sessions_dir() / f"{name}.json"
                    s.save(str(p))
                    return self._send(200, {"saved": str(p)})
                if path == "/api/save_report":
                    p = sessions_dir() / (time.strftime("report-%Y%m%d-%H%M%S") + ".html")
                    p.write_text(build_report(s), encoding="utf-8")
                    return self._send(200, {"saved": str(p)})
                if path == "/api/volumes":
                    from .patternfiles import usb_volumes
                    return self._send(200, {"volumes": usb_volumes()})
                if path == "/api/copy_patterns":
                    from .patternfiles import copy_to_volume
                    return self._send(200, copy_to_volume(b["dir"], b["volume"]))
                if path == "/api/hgig_advice":
                    from .gaming import advice
                    return self._send(200, advice(s, b.get("preference", "accurate"), b.get("game_behavior", "unknown"),
                                                  b.get("game", ""), b.get("console", "")))
                if path == "/api/make_patterns":
                    from .patternfiles import generate
                    res = generate(b.get("out") or str(Path.home() / "Movies" / "Nitpick Patterns"), b.get("format", "hdr10"),
                                   window_pct=int(b.get("window_pct", 10)), seconds=int(b.get("seconds", 30)),
                                   accuracy=b.get("accuracy", "standard"))
                    return self._send(200, res)
                return self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                log.exception("%s %s failed", self.command, path)  # → Nitpick.log and the recent-lines ring
                return self._send(500, {"error": str(e), "trace": traceback.format_exc()[-2000:]})
            finally:
                log.debug("POST %s", path)
    return H


def serve(app: App, port: int = 8765, open_browser: bool = True, token: str | None = None) -> ThreadingHTTPServer:
    """Local listener. With a token, every request needs ?t=<token> once, then the SameSite cookie,
    so other web pages open in a browser can't drive /api/* on 127.0.0.1."""
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, token))
    except OSError:  # port taken (second copy running) – take any free one
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token))
    app.port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{app.port}/" + (f"?t={token}" if token else "")
    app.url = url
    log.info("Nitpick running at http://127.0.0.1:%s/", app.port)   # not the URL: it holds the launch secret
    if open_browser and not os.environ.get("TVCAL_NO_BROWSER"):
        import webbrowser
        webbrowser.open(url)
    return httpd
