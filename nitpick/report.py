"""Self-contained HTML calibration report with inline SVG charts (prints cleanly to PDF)."""
from __future__ import annotations

import datetime as dt
import html
import math

from . import colormath as cm
from .targets import MODE_LABELS

W, H, PAD = 620, 260, 42
C_BEFORE, C_AFTER, C_TARGET = "#c2410c", "#1d4ed8", "#6b7280"
C_R, C_G, C_B = "#dc2626", "#16a34a", "#2563eb"
TECHNAME = {"woled": "WOLED OLED", "qdoled": "QD-OLED", "lcd_qd": "quantum-dot LCD", "lcd_miniled": "mini-LED LCD", "lcd": "LCD"}


def _e(s) -> str:
    return html.escape(str(s))


def _fmt(v, nd=2, suffix=""):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    return f"{v:.{nd}f}{suffix}"


def _axes(xmin, xmax, ymin, ymax, xlab, ylab, xticks, yticks):
    def X(x):
        return PAD + (x - xmin) / (xmax - xmin) * (W - 2 * PAD)

    def Y(y):
        return H - PAD + 6 - (y - ymin) / (ymax - ymin) * (H - 2 * PAD)

    g = [f'<line x1="{PAD}" y1="{H-PAD+6}" x2="{W-PAD}" y2="{H-PAD+6}" stroke="#999"/>',
         f'<line x1="{PAD}" y1="{PAD-6}" x2="{PAD}" y2="{H-PAD+6}" stroke="#999"/>']
    for t in xticks:
        g.append(f'<text x="{X(t):.1f}" y="{H-PAD+22}" font-size="10" text-anchor="middle" fill="#555">{_e(t)}</text>')
    for t in yticks:
        g.append(f'<line x1="{PAD}" y1="{Y(t):.1f}" x2="{W-PAD}" y2="{Y(t):.1f}" stroke="#eee"/>'
                 f'<text x="{PAD-6}" y="{Y(t)+3:.1f}" font-size="10" text-anchor="end" fill="#555">{_e(t)}</text>')
    g.append(f'<text x="{W/2}" y="{H-6}" font-size="11" text-anchor="middle" fill="#333">{_e(xlab)}</text>')
    g.append(f'<text x="12" y="{H/2}" font-size="11" text-anchor="middle" fill="#333" transform="rotate(-90 12 {H/2})">{_e(ylab)}</text>')
    return X, Y, g


def _svg(body, title):
    return (f'<figure><figcaption>{_e(title)}</figcaption><svg viewBox="0 0 {W} {H}" width="100%" '
            f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{_e(title)}">{"".join(body)}</svg></figure>')


def _gray(rows):
    return sorted([r for r in rows if r.get("gray") and r["rgb"][0] > 0], key=lambda r: r["rgb"][0])


def chart_gray_de(before, after):
    rb, ra = _gray(before), _gray(after)
    ymax = max([r.get("de", 0) for r in rb + ra] + [3]) * 1.1
    X, Y, g = _axes(0, 100, 0, ymax, "Stimulus %", "ΔE2000", [0, 20, 40, 60, 80, 100],
                    [round(ymax * k / 4, 1) for k in range(5)])
    g.append(f'<line x1="{PAD}" y1="{Y(2):.1f}" x2="{W-PAD}" y2="{Y(2):.1f}" stroke="{C_TARGET}" stroke-dasharray="4 3"/>')
    for rows, col, off in ((rb, C_BEFORE, -3), (ra, C_AFTER, 3)):
        for r in rows:
            x = X(r["rgb"][0] * 100) + off
            g.append(f'<rect x="{x-3:.1f}" y="{Y(r.get("de",0)):.1f}" width="6" height="{Y(0)-Y(r.get("de",0)):.1f}" fill="{col}"/>')
    g.append(f'<text x="{W-PAD}" y="{PAD-10}" font-size="11" text-anchor="end"><tspan fill="{C_BEFORE}">■ before</tspan>  <tspan fill="{C_AFTER}">■ after</tspan>  <tspan fill="{C_TARGET}">- - 2.0</tspan></text>')
    return _svg(g, "Grayscale error (ΔE2000, lower is better)")


def chart_balance(rows, title):
    rs = [r for r in _gray(rows) if r.get("balance") and r["rgb"][0] >= 0.05]
    if not rs:
        return ""
    lim = max([abs(v) for r in rs for v in r["balance"]] + [3]) * 1.15
    X, Y, g = _axes(0, 100, -lim, lim, "Stimulus %", "Channel deviation %", [0, 20, 40, 60, 80, 100],
                    [round(-lim, 1), round(-lim / 2, 1), 0, round(lim / 2, 1), round(lim, 1)])
    for i, col in enumerate((C_R, C_G, C_B)):
        pts = " ".join(f"{X(r['rgb'][0]*100):.1f},{Y(r['balance'][i]):.1f}" for r in rs)
        g.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2"/>')
    return _svg(g, title)


def chart_eotf(rows, hdr):
    rs = [r for r in _gray(rows) if 0 < r["rgb"][0] < 1]
    if not rs:
        return ""
    if hdr:
        ymax = max([r["Y"] for r in rs] + [r["target_Y"] for r in rs]) * 1.1
        X, Y, g = _axes(0, 100, 0, ymax, "PQ signal %", "cd/m²", [0, 20, 40, 60, 80, 100],
                        [round(ymax * k / 4) for k in range(5)])
        key_m, key_t = "Y", "target_Y"
        title = "EOTF tracking (measured vs ST 2084 target)"
    else:
        rs = [r for r in rs if r.get("gamma")]
        X, Y, g = _axes(0, 100, 1.6, 2.8, "Stimulus %", "Point gamma", [0, 20, 40, 60, 80, 100], [1.8, 2.0, 2.2, 2.4, 2.6])
        key_m, key_t = "gamma", "target_gamma"
        title = "Gamma tracking (measured vs target)"
    for key, col, dash in ((key_t, C_TARGET, "4 3"), (key_m, C_AFTER, "")):
        pts = " ".join(f"{X(r['rgb'][0]*100):.1f},{Y(max(min(r[key], 1e9), -1e9)):.1f}" for r in rs if r.get(key) is not None)
        g.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2" stroke-dasharray="{dash}"/>')
    return _svg(g, title)


def chart_gamut(before, after, target):
    def uv(x, y):
        d = -2 * x + 12 * y + 3
        return 4 * x / d, 9 * y / d
    size = 300
    def P(u, v):
        return 30 + u / 0.62 * (size - 40), size - 30 - v / 0.62 * (size - 40)
    g = [f'<rect x="0" y="0" width="{size}" height="{size}" fill="#fafafa"/>']
    tri = [uv(*p) for p in cm.gamut_primaries_xy(target.gamut)]
    pts = " ".join("%.1f,%.1f" % P(*t) for t in tri)
    g.append(f'<polygon points="{pts}" fill="none" stroke="{C_TARGET}" stroke-dasharray="4 3"/>')
    for rows, col in ((before, C_BEFORE), (after, C_AFTER)):
        for r in rows:
            if r.get("gray") or not r.get("x") or "target_x" not in r:
                continue
            mx, my = P(*uv(r["x"], r["y"]))
            tx, ty = P(*uv(r["target_x"], r["target_y"]))
            g.append(f'<rect x="{tx-3:.1f}" y="{ty-3:.1f}" width="6" height="6" fill="none" stroke="{C_TARGET}"/>')
            g.append(f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="3.2" fill="{col}"/>')
    g.append(f'<text x="8" y="14" font-size="10"><tspan fill="{C_BEFORE}">● before</tspan> <tspan fill="{C_AFTER}">● after</tspan> □ target</text>')
    return (f'<figure><figcaption>Colors in CIE 1976 u′v′ ({_e(target.gamut)} target)</figcaption>'
            f'<svg viewBox="0 0 {size} {size}" width="{size}" xmlns="http://www.w3.org/2000/svg">{"".join(g)}</svg></figure>')


def _table(rows, hdr):
    head = ("<tr><th>Patch</th><th>Y cd/m²</th><th>Target Y</th><th>x</th><th>y</th><th>ΔE00</th>"
            + ("<th>ΔITP</th>" if hdr else "<th>Point γ</th>") + "<th>CCT</th></tr>")
    body = []
    for r in rows:
        third = _fmt(r.get("dITP"), 1) if hdr else (_fmt(r.get("gamma")) + " / " + _fmt(r.get("target_gamma")) if r.get("gamma") else "–")
        de = r.get("de")
        cls = "good" if de is not None and de < 2 else ("warn" if de is not None and de < 4 else "bad")
        body.append(f"<tr><td>{_e(r['label'])}</td><td>{_fmt(r['Y'],3)}</td><td>{_fmt(r.get('target_Y'),3)}</td>"
                    f"<td>{_fmt(r.get('x'),4)}</td><td>{_fmt(r.get('y'),4)}</td><td class='{cls}'>{_fmt(de)}</td>"
                    f"<td>{third}</td><td>{_fmt(r.get('cct'),0)}</td></tr>")
    return f"<table>{head}{''.join(body)}</table>"


def _score_card(name, before, after, extra=""):
    b = before["score"] if before else None
    a = after["score"] if after else None
    return (f'<div class="card"><div class="k">{_e(name)}</div><div class="big">{_fmt(a,0)}<small>/100</small></div>'
            f'<div>before {_fmt(b,0)} → after {_fmt(a,0)}</div>{extra}</div>')


def _corr(session) -> str:
    path = getattr(getattr(session.meter, "cfg", None), "correction", None)
    return f", correction {_e(path.rsplit('/', 1)[-1])}" if path else ""


def build_report(session) -> str:
    t = session.target
    base = session.snapshots.get("baseline", {})
    fin = session.snapshots.get("final", {})
    rb, ra = base.get("rows", []), fin.get("rows", [])
    sc = session.scores()
    panel = sc.get("panel") or {}
    panel_txt = ""
    if panel.get("score") is not None:
        panel_txt = (f'<div class="card"><div class="k">Panel quality (lottery)</div><div class="big">{_fmt(panel["score"],0)}<small>/100</small></div>'
                     f'<div>typical calibrated {_e(TECHNAME.get(panel.get("technology"), panel.get("technology")))}: {_fmt(panel.get("reference_score"),0)}</div>'
                     f'<div><b>{_e(panel.get("verdict") or "")}</b></div></div>')
    parts = ""
    if panel.get("parts"):
        parts = "<table><tr><th>Panel component</th><th>Yours</th><th>Typical</th></tr>" + "".join(
            f"<tr><td>{_e(k)}</td><td>{_fmt(v,0)}</td><td>{_fmt((panel.get('reference_parts') or {}).get(k),0)}</td></tr>"
            for k, v in panel["parts"].items()) + "</table>"
        if panel.get("caveats"):
            parts += "<ul>" + "".join(f"<li>{_e(c)}</li>" for c in panel["caveats"]) + "</ul>"
    changed = {cid: v for cid, v in session.values.items() if v != session.controls[cid].default}
    vals = "".join(f"<tr><td>{_e(session.controls[c].label)}</td><td>{v}</td><td class='path'>{_e(session.controls[c].path)}</td></tr>"
                   for c, v in sorted(changed.items()))
    hist = "".join(
        f"<tr><td>{_e(h['step'])}{(' ' + _e(h['key'])) if h.get('key') else ''}</td>"
        f"<td>{_e('; '.join(m['text'] for m in h['moves']))}</td><td>{_fmt(h.get('before'))}</td>"
        f"<td>{_fmt(h.get('predicted'))}</td><td>{_fmt(h.get('actual'))}</td></tr>" for h in session.history)
    sb, sa = base.get("summary"), fin.get("summary")
    check = ""
    if fin.get("rows"):
        from .workflow import STEPS
        names, grade = dict(STEPS), {"reference": "✓✓ Reference", "good": "✓ Good", "needs_work": "⚠ Needs work"}
        cl = session.final_checklist(fin)
        fix = lambda f: "–" if not f else _e(names.get(f["step"], f["step"]) + (  # noqa: E731
            f" – {f['key']}{'%' if f['step'] == 'wbmp' else ''}" if f.get("key") is not None else ""))
        check = ("<h2>Final checklist" + (" – reference-grade" if cl and all(c["status"] == "reference" for c in cl) else "")
                 + "</h2><table><tr><th>Area</th><th>Result</th><th>Worst spot</th><th>Fix in</th></tr>"
                 + "".join(f"<tr><td>{_e(c['area'])}</td><td class='{'good' if c['status'] != 'needs_work' else 'warn'}'>"
                           f"{grade[c['status']]}</td><td>{_e(c['worst'])}</td><td>{fix(c['fix'])}</td></tr>" for c in cl)
                 + "</table>")

    def srow(label, key, sub="avg"):
        return (f"<tr><td>{label}</td><td>{_fmt((sb or {}).get(key, {}).get(sub) if sb else None)}</td>"
                f"<td>{_fmt((sa or {}).get(key, {}).get(sub) if sa else None)}</td></tr>")

    summary = ("<table><tr><th>Metric</th><th>Before</th><th>After</th></tr>"
               + srow("Grayscale ΔE00 avg", "gray_de") + srow("Grayscale ΔE00 max", "gray_de", "max")
               + srow("Grayscale ΔE00 (color only) max", "gray_de_chroma", "max")
               + srow("Color ΔE00 avg", "color_de") + srow("Color ΔE00 max", "color_de", "max")
               + (srow("ΔITP avg", "dITP") if t.hdr else
                  f"<tr><td>Average gamma (10–90%)</td><td>{_fmt((sb or {}).get('avg_gamma'))}</td><td>{_fmt((sa or {}).get('avg_gamma'))}</td></tr>")
               + "</table>")
    lum = (f"Peak {_fmt(session.hdr_peak,0)} cd/m²" if t.hdr else
           f"White {_fmt(session.Lw,1)} cd/m², black {_fmt(session.Lb,4)} cd/m², contrast "
           f"{_fmt((session.Lw or 0)/session.Lb,0) if session.Lb and session.Lb > 1e-4 else '∞'}:1")
    unif = ""
    if session.uniformity:
        u = session.uniformity
        unif = (f"<h2>Uniformity ({u['grid']}×{u['grid']})</h2><p>Max color shift ΔE00 {_fmt(u['max_de'])}, "
                f"max luminance deviation {_fmt(u['max_lum_dev_pct'],1)}% versus center.</p>")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>TV calibration report</title>
<style>
body{{font:14px -apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#111}}
h1{{font-size:22px;margin-bottom:4px}} h2{{font-size:16px;margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;margin:8px 0;font-size:12.5px}} td,th{{border-bottom:1px solid #eee;padding:4px 6px;text-align:left}}
th{{background:#f6f6f6}} .good{{color:#15803d}} .warn{{color:#b45309}} .bad{{color:#b91c1c}} .path{{color:#555;font-size:11.5px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap}} .card{{border:1px solid #ddd;border-radius:8px;padding:10px 14px;min-width:180px}}
.k{{color:#555;font-size:12px}} .big{{font-size:30px;font-weight:600}} small{{font-size:13px;color:#777}}
figure{{margin:12px 0}} figcaption{{font-weight:600;margin-bottom:4px}} .meta{{color:#555}}
@media print{{body{{margin:0}} h2{{break-after:avoid}} figure,table{{break-inside:avoid}}}}
</style></head><body>
<h1>TV calibration report</h1>
<div class="meta">{_e(session.profile.name)} ({_e(session.profile.year)}) · {_e(MODE_LABELS.get(session.s.mode, session.s.mode))} ·
{_e(t.gamut)} / {_e(t.eotf + (" " + str(t.gamma) if t.eotf == "power" else ""))} / D65 · accuracy profile {_e(session.s.accuracy)} · room {_e(session.s.room)} · {dt.datetime.now():%Y-%m-%d %H:%M}<br>{_e(lum)}</div>
<h2>Scores</h2><div class="cards">{_score_card("Accuracy", sc.get("accuracy_before"), sc.get("accuracy_after"))}{panel_txt}</div>
{parts}
{check}
<h2>Summary</h2>{summary}
{chart_gray_de(rb, ra) if ra else ""}
{chart_balance(ra, "RGB balance after calibration (0 = neutral)") if ra else ""}
{chart_balance(rb, "RGB balance before calibration") if rb else ""}
{chart_eotf(ra or rb, t.hdr)}
{chart_gamut(rb, ra, t) if (ra or rb) else ""}
{unif}
<h2>Final TV settings (re-enter these on other inputs if needed)</h2>
<table><tr><th>Control</th><th>Value</th><th>Where</th></tr>{vals or "<tr><td colspan=3>No changes from defaults recorded.</td></tr>"}</table>
<h2>Adjustment history (predicted vs actual)</h2>
<table><tr><th>Step</th><th>Changes</th><th>Before</th><th>Predicted</th><th>Actual</th></tr>{hist or "<tr><td colspan=5>–</td></tr>"}</table>
<h2>Final measurements</h2>{_table(ra or rb, t.hdr)}
<p class="meta">Meter: {_e(getattr(session.meter, "name", "?"))}{_corr(session)}. Color math: DisplayCAL colormath (GPL-3.0). Scores compare against rough
technology-class expectations, not lab data for your model.</p>
</body></html>"""
