"""One TV's calibrations at a glance: a page with a before/after chart per mode, the numbers that got better and every
setting Nitpick changed, and the same as a CSV spreadsheet (one row per number or setting, easy to parse)."""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
from pathlib import Path

from .library import measured

ROWS = [  # (key, label, lower is better, decimals)
    ("gray_de", "Gray error, average (ΔE)", True, 2), ("gray_de_max", "Gray error, worst (ΔE)", True, 2),
    ("color_de", "Color error, average (ΔE)", True, 2), ("color_de_max", "Color error, worst (ΔE)", True, 2),
    ("gamma", "Gamma (average)", None, 2), ("white_nits", "White (nits)", None, 0), ("peak_nits", "HDR peak (nits)", None, 0),
]


def _fill_from_autosave(cal: dict, sessions: Path) -> dict:
    """Calibrations saved before summaries existed: their numbers and starting values are in the session autosave."""
    if cal.get("measured") or not cal.get("report"):
        return cal
    started = Path(cal["report"]).stem.split("-")[1:3]   # report-20261219-220259-sdr_movie
    try:
        d = json.loads((sessions / f"autosave-{'-'.join(started)}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cal
    snaps = d.get("snapshots") or {}
    before = (snaps.get("baseline") or {}).get("values") or {}
    return {**cal, "measured": {"before": measured(snaps.get("baseline")), "after": measured(snaps.get("final"))},
            "settings": [{**s, "before": before.get(s["cid"])} for s in cal.get("settings", [])]}


def latest_by_mode(tv: dict, sessions: Path) -> list[dict]:
    """Per mode: the TV as it was before Nitpick first calibrated that mode, and as the latest calibration (or quick
    check) left it."""
    modes = {}
    for c in sorted(tv.get("calibrations") or [], key=lambda c: c["date"]):
        modes.setdefault(c["mode"], []).append(_fill_from_autosave(c, sessions))
    out = []
    for cals in modes.values():
        last = cals[-1]
        first = next((c for c in cals if c.get("score_before") is not None), cals[0])   # a quick check has no "before"
        start = {s["cid"]: s.get("before") for s in first.get("settings", [])}
        out.append({**last, "first_date": first["date"], "score_before": first.get("score_before"),
                    "measured": {"before": (first.get("measured") or {}).get("before"),
                                 "after": (last.get("measured") or {}).get("after")},
                    "settings": [{**s, "before": start.get(s["cid"])} for s in last.get("settings", [])],
                    "runs": len(cals)})
    return sorted(out, key=lambda c: c["date"])


def _better(before, after, lower) -> str:
    if before is None or after is None or lower is None or not before:
        return ""
    pct = (before - after) / abs(before) * 100
    return f"{pct:.0f}% better" if pct > 0.5 else f"{-pct:.0f}% worse" if pct < -0.5 else "same"


def _num(v, nd=2) -> str:
    return "" if v is None else f"{v:.{nd}f}" if isinstance(v, float) else str(v)


def changes(cal: dict) -> list[dict]:
    """Settings Nitpick changed: before → after when the starting values are known, else changed from the default."""
    out = []
    for s in cal.get("settings", []):
        if s.get("before") is not None:
            if s["before"] != s["value"]:
                out.append({**s, "from": s["before"]})
        elif s.get("changed"):
            out.append({**s, "from": "default"})
    return out


def to_csv(tv: dict, sessions: Path) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["tv", "mode", "date", "kind", "item", "menu_path", "before", "after", "change"])
    for c in latest_by_mode(tv, sessions):
        day = dt.datetime.fromtimestamp(c["date"]).strftime("%Y-%m-%d %H:%M")
        b, a = c.get("score_before"), c.get("score_after")
        w.writerow([tv["name"], c["mode_label"], day, "score", "Accuracy score (0-100)", "", _num(b, 1), _num(a, 1),
                    f"{a - b:+.1f}" if a is not None and b is not None else ""])
        m = c.get("measured") or {}
        for key, label, lower, nd in ROWS:
            vb, va = (m.get("before") or {}).get(key), (m.get("after") or {}).get(key)
            if vb is not None or va is not None:
                w.writerow([tv["name"], c["mode_label"], day, "measured", label, "", _num(vb, nd), _num(va, nd),
                            _better(vb, va, lower)])
        for s in changes(c):
            change = f"{s['value'] - s['from']:+d}" if isinstance(s["from"], int) else ""
            w.writerow([tv["name"], c["mode_label"], day, "setting", s["label"], s["path"], s["from"], s["value"], change])
    return buf.getvalue()


def _bars(cals: list[dict]) -> str:
    """Before and after accuracy per mode, as horizontal bars (0–100)."""
    row, w0, w = 46, 170, 400
    svg = []
    for i, c in enumerate(cals):
        y = 10 + i * row
        b, a = c.get("score_before"), c.get("score_after")
        svg.append(f'<text x="0" y="{y + 18}" font-size="13">{html.escape(c["mode_label"])}</text>')
        for j, (v, col, name) in enumerate(((b, "#c2410c", "before"), (a, "#1d4ed8", "after"))):
            if v is None:
                continue
            yy = y + j * 17
            svg.append(f'<rect x="{w0}" y="{yy}" width="{max(1, v / 100 * w):.0f}" height="14" fill="{col}" rx="3">'
                       f'<title>{name}: {v:.0f}</title></rect><text x="{w0 + v / 100 * w + 6:.0f}" y="{yy + 12}" '
                       f'font-size="12">{name} {v:.0f}</text>')
    h = 10 + len(cals) * row
    return (f'<svg viewBox="0 0 {w0 + w + 90} {h}" width="100%" role="img" aria-label="Accuracy before and after, '
            f'per mode">{"".join(svg)}</svg>')


def to_html(tv: dict, sessions: Path) -> str:
    cals = latest_by_mode(tv, sessions)
    e = lambda v: html.escape(str(v))   # noqa: E731
    parts = []
    for c in cals:
        b, a = c.get("score_before"), c.get("score_after")
        head = (f"{b:.0f} → {a:.0f} (+{a - b:.0f} points)" if a is not None and b is not None
                else f"{a:.0f}" if a is not None else "–")
        m = c.get("measured") or {}
        nums = "".join(f"<tr><td>{e(label)}</td><td>{_num((m.get('before') or {}).get(k), nd)}</td>"
                       f"<td><b>{_num((m.get('after') or {}).get(k), nd)}</b></td>"
                       f"<td>{_better((m.get('before') or {}).get(k), (m.get('after') or {}).get(k), lower)}</td></tr>"
                       for k, label, lower, nd in ROWS
                       if (m.get("before") or {}).get(k) is not None or (m.get("after") or {}).get(k) is not None)
        ch = changes(c)
        sets = "".join(f"<tr><td>{e(s['label'])}</td><td class='path'>{e(s['path'])}</td><td>{e(s['from'])}</td>"
                       f"<td><b>{e(s['value'])}</b></td></tr>" for s in ch)
        checks = "".join(f"<li>{'✓✓' if k['status'] == 'reference' else '✓' if k['status'] == 'good' else '⚠'} "
                         f"{e(k['area'])}: {e(k['worst'])}</li>" for k in c.get("checklist", []))
        d0, d1 = dt.datetime.fromtimestamp(c["first_date"]), dt.datetime.fromtimestamp(c["date"])
        when = (f"{d1:%b %d, %Y}" if d0.date() == d1.date() else f"{d0:%b %d} – {d1:%b %d, %Y}") + \
            (f", {c['runs']} runs" if c.get("runs", 1) > 1 else "")
        parts.append(f"""<h2>{e(c['mode_label'])} <small>{when}</small></h2>
<p class="score">Accuracy {e(head)}</p><p class="meta">On the TV: Picture Mode → {e(c.get('picture_mode') or '')}</p>
{f'<table><tr><th>Measured</th><th>Before</th><th>After</th><th>Change</th></tr>{nums}</table>' if nums else ''}
{f'<ul>{checks}</ul>' if checks else ''}
<h3>What Nitpick changed ({len(ch)})</h3>
{f'<table><tr><th>Setting</th><th>Where</th><th>Before</th><th>After</th></tr>{sets}</table>' if ch else '<p>Nothing.</p>'}""")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{e(tv['name'])} – calibration summary</title>
<style>body{{font:14px -apple-system,Helvetica,Arial,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#111}}
h1{{font-size:22px;margin-bottom:2px}} h2{{font-size:17px;margin-top:30px;border-bottom:1px solid #ddd;padding-bottom:4px}}
h2 small{{color:#777;font-weight:400;font-size:13px}} h3{{font-size:14px;margin:16px 0 4px}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}} td,th{{border-bottom:1px solid #eee;padding:4px 6px;text-align:left}}
th{{background:#f6f6f6}} .path{{color:#555;font-size:11.5px}} .meta{{color:#555}} .score{{font-size:18px;font-weight:600;margin:6px 0}}
@media print{{body{{margin:0}} h2{{break-after:avoid}} table{{break-inside:avoid}}}}</style></head><body>
<h1>{e(tv['name'])} – calibration summary</h1>
<p class="meta">{e(tv.get('model') or tv.get('profile_name') or '')}{' · ' + str(tv['year']) if tv.get('year') else ''} · made {dt.datetime.now():%b %d, %Y}</p>
<h2>Accuracy before and after <small>0–100, higher is better</small></h2>{_bars(cals)}
{''.join(parts) or '<p>No calibrations yet.</p>'}
<p class="meta">“Before” is the TV before Nitpick first calibrated that mode; “after” is how the latest run left it.
“% better” is how much smaller the error got. The same numbers are in the CSV file next to this page.</p>
</body></html>"""
