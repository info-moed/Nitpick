"""MCP server (stdio) so an MCP-capable assistant can drive the running Nitpick app.

    Nitpick.app/Contents/MacOS/Nitpick --mcp        (or: python -m nitpick --mcp)

The bridge doesn't touch the meter or the TV itself: it forwards each tool call to the Nitpick
app that is already open, so the window, the meter, the TV pattern and the session stay shared and
the window follows along. The app writes its local address and per-launch secret to
~/Library/Application Support/Nitpick/connection.json (readable only by you) when it starts.

Protocol: newline-delimited JSON-RPC 2.0 on stdin/stdout (MCP stdio transport), tools only.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import quote

from . import __version__
from .tvdb import user_dir

STEPS = ["setup", "metercheck", "warmup", "baseline", "adjust", "levels", "wb2", "eotf", "wbmp", "cms", "gaming", "uniformity", "verify", "auto"]


def connection_file():
    return user_dir().parent / "connection.json"


def write_connection(port: int, token: str):
    """Called by the app at launch. 0600: the secret is what keeps other programs' web pages out."""
    p = connection_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"port": port, "token": token, "pid": os.getpid()}, fh)


# ---------------------------------------------------------------------------
# Talking to the running app
# ---------------------------------------------------------------------------
class NotRunning(RuntimeError):
    pass


def _api(path: str, body=None, timeout: float = 120):
    try:
        conn = json.loads(connection_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise NotRunning("Nitpick isn't open. Open Nitpick.app, then try again.") from None
    url = f"http://127.0.0.1:{conn['port']}{path}{'&' if '?' in path else '?'}t={quote(conn['token'])}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise NotRunning("Nitpick was restarted or closed. Open Nitpick.app, then try again.") from None
        raw = e.read()
    except (urllib.error.URLError, ConnectionError) as e:
        raise NotRunning(f"Nitpick isn't open ({e}). Open Nitpick.app, then try again.") from None
    out = json.loads(raw or b"{}") if raw[:1] in (b"{", b"[") else raw.decode("utf-8", "replace")
    if isinstance(out, dict) and out.get("error"):
        raise RuntimeError(out["error"])
    return out


def _brief(res: dict | None) -> dict | None:
    """The parts of a step result a person acts on (the full rows stay in the app and the report)."""
    if not isinstance(res, dict):
        return res
    keep = ("metric", "passed", "messages", "summary", "baseline", "checklist", "scores", "retest", "anchor", "point",
            "color", "errors", "peak", "clip", "behavior", "Y", "de_white", "cct", "duv", "bars", "target_nits",
            "lum_err_pct", "lum_note", "ready", "max_de", "max_lum_dev_pct", "items", "picture_mode", "notes",
            "problems", "white_nits", "black_nits", "spread_pct", "correction_ab", "auto")
    out = {k: res[k] for k in keep if k in res}
    sug = res.get("suggestion") or ({"moves": res["moves"]} if "moves" in res else None)
    if sug:
        out["moves"] = [{k: m.get(k) for k in ("cid", "label", "from", "to", "delta", "path")} for m in sug.get("moves", [])]
        if sug.get("predicted") is not None:
            out["predicted_after_moves"] = sug["predicted"]
    return out


def _job_report(job: dict) -> dict:
    out = {"state": job.get("state"), "step": job.get("step"), "key": job.get("key")}
    if job.get("prompt"):
        out["waiting_for_person"] = job["prompt"].get("message")
        out["then"] = "Call nitpick_continue once they've done it."
    if job.get("progress") and job["progress"].get("n"):
        p = job["progress"]
        out["progress"] = f"{p['i']} of {p['n']} ({p.get('label')}), about {max(1, round(p.get('eta_s', 0) / 60))} min left"
    if job.get("state") == "done":
        out["result"] = _brief(job.get("result"))
    if job.get("state") == "error":
        out["error"] = job.get("error")
        out["diagnostics"] = job.get("diagnostics")
        out["next"] = "Nitpick stopped at this point. Read nitpick_log (problems_only) to see what failed."
    if job.get("saved_to"):
        out["saved_to_my_tvs"] = job["saved_to"]
    return out


def _wait(wait_s: float) -> dict:
    end = time.time() + max(0.0, wait_s)
    while True:
        job = _api("/api/job")
        if job.get("state") != "running" or job.get("prompt") or time.time() >= end:
            return _job_report(job)
        time.sleep(0.5)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def t_info(_):
    i = _api("/api/info")
    return {"simulate": i["simulate"], "spotread": i["spotread"],
            "tvs": [{k: t[k] for k in ("id", "name", "brand", "years", "modes", "display_tech")} for t in i["tvs"]],
            "modes": i["modes"], "accuracy": {k: v["label"] for k, v in i["accuracy"].items()},
            "rooms": {k: v["label"] for k, v in i["rooms"].items()},
            "displays": [{k: d[k] for k in ("id", "name", "builtin")} for d in i["displays"]],
            "detected_tvs": i["detected"],
            "panels": [{"id": p["id"], "brand": p["brand"], "label": p["label"],
                        "correction_by_year": {y: c and {"name": c["label"], "exact": c["exact"]} for y, c in p["by_year"].items()}}
                       for p in i["panels"]],
            "saved_sessions": i["saved_sessions"]}


def t_start(a):
    body = {k: a[k] for k in ("tv_id", "mode", "year", "accuracy", "nits", "room", "pattern_source", "display_id",
                              "correction", "display_type", "port", "resume", "panel", "tv_name") if a.get(k) is not None}
    if "resume" not in body and not ("tv_id" in body and "mode" in body):
        raise ValueError("Give tv_id and mode (see nitpick_info), or resume with a saved session's name.")
    if "port" not in body and not _api("/api/info")["simulate"]:  # the meter, not a Bluetooth serial port
        inst = [p for p in (_api("/api/probe", {}).get("ports") or []) if p.get("instrument")]
        if inst:
            body["port"] = inst[0]["port"]
    if "display_id" not in body:  # same default as the window: the first screen that isn't the Mac's own
        tv = next((d for d in _api("/api/info")["displays"] if not d["builtin"]), None)
        if tv:
            body["display_id"] = tv["id"]
    st = _api("/api/session", body)
    return {"started": True, "tv": st["profile"]["name"], "year": st["profile"]["year"], "mode": st["settings"]["mode"],
            "accuracy": st["settings"]["accuracy"], "target": {k: st["target"].get(k) for k in ("gamut", "eotf", "gamma")},
            "steps": [s for s in st["steps"] if s["available"]], "setup_checklist": st["checklist"]}


def t_status(_):
    st = _api("/api/state")
    out = {"session": st.get("active", False), "job": _job_report(_api("/api/job"))}
    if st.get("active"):
        out.update(tv=st["profile"]["name"], mode=st["settings"]["mode"], accuracy=st["settings"]["accuracy"],
                   white_nits=st.get("Lw"), black_nits=st.get("Lb"), hdr_peak=st.get("hdr_peak"),
                   steps=[{"id": s["id"], "label": s["label"], "recommended": s["recommended"]}
                          for s in st["steps"] if s["available"]],
                   multipoint_points=st.get("wbmp_points"), cms_colors=st.get("cms_colors"),
                   results={k: {"metric": v.get("metric"), "passed": v.get("passed")}
                            for k, v in (st.get("results") or {}).items() if isinstance(v, dict)})
    return out


def t_run(a):
    if a["step"] not in STEPS:
        raise ValueError(f"step must be one of {STEPS}")
    _api("/api/run", {"step": a["step"], "key": a.get("key")})
    return _wait(float(a.get("wait_seconds", 50)))


def t_continue(a):
    _api("/api/ack", {})
    return _wait(float(a.get("wait_seconds", 50)))


def t_wait(a):
    return _wait(float(a.get("wait_seconds", 50)))


def t_apply(a):
    step, key = a["step"], a.get("key")
    rk = f"{step}:{key}" if key is not None else step
    res = (_api("/api/state").get("results") or {}).get(rk)
    if not res:
        raise ValueError(f"No result for {rk} yet: run that step first.")
    moves = (res.get("suggestion") or {}).get("moves") or []
    if a.get("only"):
        moves = [m for m in moves if m["cid"] in a["only"]]
    if not moves:
        return {"applied": [], "note": "Nothing to apply."}
    _api("/api/lgtv/apply" if a.get("on_tv") else "/api/apply", {"step": step, "key": key, "moves": moves})
    return {"applied": [{"cid": m["cid"], "to": m["to"]} for m in moves], "set_on_tv": bool(a.get("on_tv")),
            "next": "Re-run the same step to measure the result (nitpick_run_step)."}


def t_tv_connect(a):
    return _api("/api/lgtv/connect", {"host": a["host"]})


def t_tv_restore(_):
    return _api("/api/lgtv/restore", {})


def t_tvs(_):
    return _api("/api/tvs")


def t_log(a):
    q = f"?lines={int(a.get('lines', 200))}&problems={'1' if a.get('problems_only') else '0'}"
    return _api("/api/log" + q)


def t_verbose(a):
    return _api("/api/verbose", {"on": bool(a.get("on", True))})


def t_values(a):
    _api("/api/values", {"values": {k: int(v) for k, v in a["values"].items()}})
    return {"ok": True}


def t_stop(_):
    _api("/api/stop", {})
    return _wait(10)


def t_diagnostics(_):
    return _api("/api/diagnostics", {})


def t_report(_):
    return _api("/api/save_report", {})


S = {"type": "string"}
TOOLS = {
    "nitpick_info": (t_info, "What Nitpick can calibrate here: TV profiles (ids, years, modes), screens, whether the "
                             "meter software is installed, TVs detected over HDMI, and whether it's in Demo Mode.", {}),
    "nitpick_start_session": (t_start, "Start a calibration session (replaces the current one), or continue a saved "
                                       "one with resume (a name from nitpick_info's saved_sessions; tv_id/mode are then "
                                       "taken from it). Returns the TV setup checklist the person must do on the TV "
                                       "first, and the available steps. Run metercheck before long measurements.",
                              {"resume": S, "tv_id": S, "mode": S,
                               "tv_name": {"type": "string", "description": "the person's name for this TV, e.g. "
                                           "\"Den room\"; the finished calibration is saved under it. Ask the person: without it, "
                                           "every unnamed TV of a brand is filed together"},
                               "panel": {"type": "string", "description": "panel type id from nitpick_info panels (for the "
                                         "TV's brand), e.g. woled_tandem for an LG C6H; its meter correction is applied "
                                         "automatically"}, "year": {"type": "integer"},
                               "accuracy": {"type": "string", "enum": ["quick", "standard", "thorough", "reference", "supreme"]},
                               "nits": {"type": "number", "description": "SDR white target; leave out for maximum brightness"},
                               "room": {"type": "string", "enum": ["dark", "dim", "bright"]},
                               "display_id": {"type": "integer", "description": "TV screen id from nitpick_info (default: first external screen)"},
                               "pattern_source": {"type": "string", "enum": ["mac", "mac_hdr", "usb_files", "pgenerator"]},
                               "correction": {"type": "string", "description": "only to override the automatic correction: a .ccss/.ccmx path"},
                               "display_type": {"type": "string", "description": "spotread -y display type key"},
                               "port": {"type": "integer", "description": "spotread instrument port"}}),
    "nitpick_status": (t_status, "Current session, step results so far, and what is running or waiting for the person.", {}),
    "nitpick_run_step": (t_run, "Measure one step and get the analysis plus the exact TV menu moves to make. Steps: "
                                + ", ".join(STEPS) + ". key: multipoint point (e.g. 90) for wbmp, color (e.g. red) for cms, "
                                "grid size for uniformity. auto (LG TV connected over the network): every measuring step in one run, "
                                "setting each suggestion on the TV and measuring again, then the final check (key then_hdr: then the "
                                "Mac switches the TV to HDR and the same runs for HDR10) – after "
                                "the person has done the setup checklist and metercheck passed. Waits up to wait_seconds; long sweeps keep running – then use "
                                "nitpick_wait. If the person must do something (move the meter, play a USB file) the reply "
                                "says so: tell them, then call nitpick_continue.",
                         {"step": {"type": "string", "enum": STEPS}, "key": S, "wait_seconds": {"type": "number"}}, ["step"]),
    "nitpick_continue": (t_continue, "The person has done what Nitpick asked (meter moved, pattern playing): carry on.",
                         {"wait_seconds": {"type": "number"}}),
    "nitpick_wait": (t_wait, "Wait for the running step to finish (or to need the person) and return its result.",
                     {"wait_seconds": {"type": "number"}}),
    "nitpick_apply_suggestion": (t_apply, "Record that the person made the suggested TV changes for a step (all of them, "
                                          "or only the listed control ids). Then re-run the step to see predicted vs actual.",
                                 {"step": S, "key": S, "only": {"type": "array", "items": S},
                                  "on_tv": {"type": "boolean", "description": "LG connected over the network: set the "
                                            "values on the TV yourself instead of the person pressing the remote"}},
                                 ["step"]),
    "nitpick_log": (t_log, "Recent lines of Nitpick's log (home folder and account name removed): steps, errors "
                           "with tracebacks, and with verbose logging every measurement, meter answer and request. "
                           "Use after a failure to find out what went wrong.",
                    {"lines": {"type": "integer"}, "problems_only": {"type": "boolean"}}),
    "nitpick_set_verbose": (t_verbose, "Turn verbose logging on (or off) – before re-running a step that failed.",
                            {"on": {"type": "boolean"}}),
    "nitpick_my_tvs": (t_tvs, "The person's TVs by name (\"Den room\", \"Kitchen\" …): every saved calibration "
                              "per picture mode with its date, scores, picture mode to select and all TV settings, and "
                              "when each TV is due for a re-check.", {}),
    "nitpick_tv_connect": (t_tv_connect, "LG TVs: connect over the home network (IP address from the TV's network "
                                         "settings) so Nitpick can set picture values itself. The first time, the "
                                         "person must choose Allow on the TV. Saves the TV's current values first.",
                           {"host": S}, ["host"]),
    "nitpick_tv_restore": (t_tv_restore, "LG TVs: put back the picture values the TV had before Nitpick changed them.", {}),
    "nitpick_set_values": (t_values, "Tell Nitpick what the TV's controls actually show (control id → value), e.g. when "
                                     "the person set something different from the suggestion.",
                           {"values": {"type": "object", "additionalProperties": {"type": "integer"}}}, ["values"]),
    "nitpick_stop": (t_stop, "Stop the running step (also one waiting for the person). Nothing half-measured is kept.", {}),
    "nitpick_save_diagnostics": (t_diagnostics, "Save a diagnostics zip (log, session, the meter's raw output, "
                                                "screens, corrections, last error; home folder and account name "
                                                "removed) when something goes wrong, and return its path.", {}),
    "nitpick_save_report": (t_report, "Save the calibration report (HTML, before/after scores, final TV settings) and "
                                      "return its path.", {}),
}


def _schema(props, required=()):
    return {"type": "object", "properties": props, **({"required": list(required)} if required else {})}


def handle(msg: dict) -> dict | None:
    """One JSON-RPC message in, one response out (None for notifications)."""
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None  # notifications (initialized, cancelled …) need no answer
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "nitpick", "version": __version__},
                  "instructions": "Nitpick calibrates Samsung and LG TVs with a meter, using the TV's own menus. "
                                  "Typical flow: nitpick_info → nitpick_start_session → walk the person through the "
                                  "setup checklist → nitpick_run_step baseline → for each step: run, tell the person "
                                  "the moves, nitpick_apply_suggestion, run again until passed → verify → "
                                  "nitpick_save_report. The Nitpick app must be open."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": _schema(*spec)} for n, (_, d, *spec) in TOOLS.items()]}
    elif method == "tools/call":
        name = params.get("name")
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool {name}"}}
        try:
            text, err = json.dumps(TOOLS[name][0](params.get("arguments") or {}), ensure_ascii=False, indent=1), False
        except Exception as e:  # noqa: BLE001  – reported to the model, which can tell the person
            text, err = str(e), True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve_stdio():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            out = handle(msg) if isinstance(msg, dict) else None
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
