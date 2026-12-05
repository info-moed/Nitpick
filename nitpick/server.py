"""Local web UI + JSON API (stdlib only). Binds to 127.0.0.1.

The wizard UI runs in your browser on the Mac's own screen; patches go full-screen on the TV.
Long steps run in a background job; the UI polls /api/job. A step that needs you
(move the meter, start a USB pattern file) raises a prompt that the UI answers with /api/ack.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__
from .meter import (PANELS, MeterConfig, MeterError, SimulatedMeter, best_correction, find_corrections, find_spotread,
                    open_meter, probe)
from .patterns import SimPattern, StatePattern
from .report import build_report
from .targets import MODE_LABELS, TARGETS
from .tvdb import TVDatabase, user_dir
from .workflow import ACCURACY, ROOMS, STEPS, Session, Settings, Stopped, estimate_plan, restore

UI_DIR = Path(__file__).parent / "ui"


def sessions_dir() -> Path:
    d = user_dir().parent / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


class App:
    def __init__(self, simulate: bool = False, mac_patterns=None, list_displays=None):
        self.db = TVDatabase()
        self.simulate = simulate
        self.mac_patterns = mac_patterns          # callable(display_id) -> PatternOutput, on macOS
        self.list_displays = list_displays or (lambda: [])
        self.session: Session | None = None
        self.meter = None
        self.pattern = None
        self.job = {"state": "idle"}
        self.prompt = None
        self._prompt_ev = threading.Event()
        self.live = False
        self.live_data = None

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

    def start_session(self, body) -> dict:
        saved = None
        if body.get("resume"):  # continue a saved session: its TV, mode and targets win over the form
            saved = json.loads((sessions_dir() / Path(body["resume"]).name).read_text(encoding="utf-8"))
            st = saved["settings"]
            body = {**body, "tv_id": saved["profile"], "year": saved.get("year"), "mode": st["mode"],
                    "accuracy": st.get("accuracy", "standard"), "nits": st.get("sdr_white_nits"),
                    "room": st.get("room", "dim"), "lux": st.get("ambient_lux"), "window_pct": st.get("window_pct", 18),
                    "wb2_high": st.get("wb2_high", 0.8)}
        self.stop_live()
        if self.meter:
            self.meter.close()
        tv_id, year, mode = body["tv_id"], body.get("year"), body["mode"]
        prof = self.db.get(tv_id, int(year) if year else None)
        if mode not in prof.modes():
            raise ValueError(f"{prof.name} has no '{mode}' mode")
        st = Settings(tv_id=tv_id, year=prof.year, mode=mode, accuracy=body.get("accuracy", "standard"),
                      sdr_white_nits=float(body["nits"]) if body.get("nits") else None,
                      window_pct=int(body.get("window_pct", 18)), room=body.get("room", "dim"),
                      ambient_lux=float(body["lux"]) if body.get("lux") not in (None, "") else None,
                      wb2_high=float(body.get("wb2_high", 0.8)), panel=body.get("panel") or None)
        source = body.get("pattern_source") or prof.mode(mode).get("pattern_source", "mac")
        if not self.simulate and source in ("mac", "mac_hdr") and not (self.mac_patterns and body.get("display_id") is not None):
            # otherwise nothing is drawn and the meter reads whatever the TV shows (e.g. a mirrored Nitpick window)
            raise ValueError("No TV screen found. Connect the TV by HDMI as an extended display (not mirrored), "
                             "then start again.")
        if self.simulate:
            from .virtualtv import VirtualTV
            tv = VirtualTV(hdr=TARGETS.get(prof.mode(mode).get("target", ""), TARGETS["sdr_movie"]).hdr or mode.startswith(("hdr", "dv", "hlg")))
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
        if saved:
            restore(self.session, saved)
            name = Path(body["resume"]).stem
            if name.startswith("autosave-"):  # keep autosaving into the same file
                self.session_started = name[len("autosave-"):]
        self.session.wait_user = self._wait_user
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
                "pattern": getattr(self.pattern, "current", None), "meter": getattr(self.meter, "name", None)}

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

    # -- jobs --------------------------------------------------------------
    def run_job(self, step: str, key=None):
        if self.job.get("state") == "running":
            raise RuntimeError("A measurement is already running")
        self.stop_live()
        s = self.session
        s.stop_flag.clear()
        self.job = {"state": "running", "step": step, "key": key, "progress": None, "t0": time.time()}

        def progress(*a):
            if len(a) == 3:
                i, n, p = a
                self.job["progress"] = {"i": i, "n": n, "label": p.label,
                                        "eta_s": (time.time() - self.job["t0"]) / max(i, 1) * (n - i)}
            else:
                self.job["progress"] = {"series": [(t, y) for t, y in a[0][-60:]]}

        def work():
            try:
                res = s.run_step(step, key, progress=progress)
                self.job.update(state="done", result=_jsonable(res))
                try:  # long runs: keep every finished step on disk in case the Mac or meter dies later
                    s.save(str(sessions_dir() / f"autosave-{self.session_started}.json"))
                except Exception as e:  # noqa: BLE001
                    print(f"autosave failed: {e}", file=sys.stderr)
            except Stopped:
                self.job.update(state="stopped")
            except (MeterError, Exception) as e:  # noqa: BLE001
                self.job.update(state="error", error=str(e), trace=traceback.format_exc()[-2000:])
        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def stop_job(self):
        """Stop: end the running step, including one waiting for the person (move the meter, play a file)."""
        if self.session:
            self.session.stop_flag.set()
        self.stop_live()
        self._prompt_ev.set()
        if isinstance(self.pattern, StatePattern):
            self.pattern.acknowledge()

    def start_live(self):
        if self.live:
            return
        self.session.stop_flag.clear()  # a Stop pressed earlier must not end this new run
        self.live = True

        def loop():
            while self.live:
                try:
                    self.live_data = _jsonable(self.session.adjust_read())
                except Exception as e:  # noqa: BLE001
                    self.live_data = {"error": str(e)}
                    time.sleep(1)
        threading.Thread(target=loop, daemon=True).start()

    def stop_live(self):
        self.live = False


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
                                            "pattern": getattr(app.pattern, "current", None)})
                if path == "/api/report":
                    return self._send(200, build_report(app.session), "text/html")
                return self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                print(f"{self.command} {path} failed:\n{traceback.format_exc()}", file=sys.stderr)  # → Nitpick.log
                return self._send(500, {"error": str(e), "trace": traceback.format_exc()[-2000:]})

        def do_POST(self):
            path = urlparse(self.path).path
            if not self._authorized():
                return self._send(403, {"error": "not authorized"})
            try:
                b = self._body()
                s = app.session
                if path == "/api/probe":
                    return self._send(200, app.probe_meter(b))
                if path == "/api/session":
                    return self._send(200, app.start_session(b))
                if path == "/api/run":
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
                print(f"{self.command} {path} failed:\n{traceback.format_exc()}", file=sys.stderr)  # → Nitpick.log
                return self._send(500, {"error": str(e), "trace": traceback.format_exc()[-2000:]})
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
    print(f"Nitpick running at {url}", file=sys.stderr)
    if open_browser and not os.environ.get("TVCAL_NO_BROWSER"):
        import webbrowser
        webbrowser.open(url)
    return httpd
