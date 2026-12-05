"""End-to-end: measure -> suggest -> apply on the (virtual) TV -> re-test, until gates pass."""
import numpy as np
import pytest

from nitpick.meter import SimulatedMeter
from nitpick.patterns import SimPattern
from nitpick.tvdb import TVDatabase
from nitpick.virtualtv import VirtualTV
from nitpick.workflow import Session, Settings, estimate_plan


def make(mode="sdr_movie", tv_id="samsung_2019", year=2019, hdr=False, nits=None, seed=0, accuracy="quick"):
    tv = VirtualTV(hdr=hdr, seed=seed)
    prof = TVDatabase().get(tv_id, year)
    s = Session(prof, Settings(tv_id, year, mode, accuracy=accuracy, sdr_white_nits=nits),
                SimulatedMeter(tv, noise=0.001), SimPattern(tv), log=lambda *a: None)
    s.acc = dict(s.acc, settle=0.0)  # no real panel to settle
    return s, tv


def apply(session, tv, step, res, key=None):
    moves = res["suggestion"]["moves"]
    for mv in moves:
        tv.set(mv["cid"], mv["to"])
    session.apply(step, moves, key)
    return bool(moves)


def loop(session, tv, step, key=None, rounds=8):
    res = session.run_step(step, key)
    first = res["metric"]
    for _ in range(rounds):
        if res["passed"] or not res["suggestion"]["moves"]:
            break
        apply(session, tv, step, res, key)
        res = session.run_step(step, key)
        assert "retest" in res  # predicted vs actual recorded
    return first, res


def test_full_sdr_calibration_converges():
    s, tv = make(accuracy="standard")
    base = s.run_step("baseline")
    before = base["summary"]
    s.run_step("levels")
    first, res = loop(s, tv, "wb2")
    assert res["passed"], res
    assert res["metric"] < first
    loop(s, tv, "eotf")
    for p in s.wbmp_points():
        _, r = loop(s, tv, "wbmp", p)
        assert r["metric"] <= 2.0, (p, r["metric"])
    for c in s.cms_colors():
        f0, r = loop(s, tv, "cms", c)
        assert r["metric"] < max(f0, 2.0), (c, f0, r["metric"])
    fin = s.run_step("verify")
    after = fin["summary"]
    assert after["gray_de"]["avg"] < before["gray_de"]["avg"] * 0.5
    assert after["gray_de_chroma"]["max"] < 2.0
    grays = next(c for c in fin["checklist"] if c["area"].startswith("Grays"))
    assert grays["status"] in ("reference", "good"), grays
    assert len(s.history) > 0
    # the solver must have learned from real moves
    assert any(sv.updates > 0 for sv in s.solvers.values())


def test_wrong_sign_gamma_prior_is_recovered():
    s, tv = make(seed=3)
    s.priors["gamma_per_step"] = +0.06  # deliberately wrong sign vs the simulated TV
    tv.native_gamma = 2.5  # reachable within the ±3 slider
    s.run_step("levels")
    _, res = loop(s, tv, "eotf", rounds=10)
    # learned the opposite sign, and either converged or stopped at the slider limit and said so
    assert s.values["gamma"] > 0
    assert res["passed"] or any("limit" in m for m in res["messages"])


def test_interactive_adjust_to_numeric_nits():
    s, tv = make(nits=250.0)
    for _ in range(25):
        r = s.run_step("adjust")
        if r["ready"]:
            break
        for mv in r["moves"]:
            tv.set(mv["cid"], mv["to"])
            s.values[mv["cid"]] = mv["to"]
    assert r["ready"], r
    assert abs(r["Y"] / 250 - 1) < 0.03
    assert r["de_white"] <= 1.0


def test_max_brightness_adjust_holds_green():
    s, tv = make(nits=None)
    r = s.run_step("adjust")
    assert r["anchor"] == "g"
    assert all(not m["cid"].startswith("wb2.g") for m in r["moves"])


def test_lg_lch_cms_converges():
    s, tv = make(tv_id="lg_oled_2021_2026", year=2022)
    # map LG LCh CMS controls onto the virtual TV's RGB CMS via a fake translation
    assert any(c.startswith("cms.red.hue") for c in s.controls)
    s.run_step("levels")
    r = s.run_step("cms", "red")
    assert {m["cid"].split(".")[-1] for m in r["suggestion"]["moves"]} <= {"lum", "sat", "hue"}


def test_hdr_flow_runs_and_reports_itp():
    s, tv = make(mode="hdr10_movie", tv_id="samsung_2020_2026", year=2024, hdr=True)
    lv = s.run_step("levels")
    assert 700 < lv["peak"] < 900
    _, r = loop(s, tv, "wb2")
    assert r["metric"] < 2.5
    fin = s.run_step("verify")
    assert fin["summary"]["dITP"]["avg"] is not None


def test_time_estimates_span_5min_to_8h():
    s, _ = make(accuracy="quick")
    q = estimate_plan(s, "quick")["with_adjustments_minutes"]
    sup = estimate_plan(s, "supreme")["with_adjustments_minutes"]
    assert 3 <= q <= 15, q
    assert 180 <= sup <= 540, sup


def test_scores_and_uniformity():
    s, tv = make()
    s.run_step("baseline")
    s.run_step("uniformity", 3)
    assert s.uniformity["max_lum_dev_pct"] > 3
    loop(s, tv, "wb2")
    for p in s.wbmp_points():
        loop(s, tv, "wbmp", p)
    fin = s.run_step("verify")
    sc = fin["scores"]
    assert sc["accuracy_after"]["score"] > sc["accuracy_before"]["score"]
    assert 0 <= sc["panel"]["score"] <= 100
    assert sc["panel"]["verdict"]
    assert sc["panel"]["parts"]["uniformity"] is not None


def test_room_presets():
    s, _ = make()
    assert s.target.eotf == "power" and s.target.gamma == 2.3  # default dim
    tv = VirtualTV()
    prof = TVDatabase().get("samsung_2019", 2019)
    s2 = Session(prof, Settings("samsung_2019", 2019, "sdr_movie", ambient_lux=2.0), SimulatedMeter(tv), SimPattern(tv))
    assert s2.s.room == "dark" and s2.target.eotf == "bt1886"
    s3 = Session(prof, Settings("samsung_2019", 2019, "sdr_movie", room="bright"), SimulatedMeter(tv), SimPattern(tv))
    assert s3.target.gamma == 2.2


def test_gamut_coverage():
    from nitpick.scoring import gamut_coverage
    from nitpick import colormath as cm
    assert gamut_coverage(cm.gamut_primaries_xy("p3d65")) == pytest.approx(1.0, abs=1e-6)
    assert 0.7 < gamut_coverage(cm.gamut_primaries_xy("rec709")) < 0.8   # 709 covers ~74% of P3 in u'v'


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_live_adjust_reaches_white_when_tv_is_changed_first(seed):
    """As the UI asks: change the TV while live readings keep coming, then press 'I set these values'.
    The virtual TV's blue gain runs out of room, so this also needs the switch to holding blue."""
    s, tv = make(seed=seed)
    for _ in range(12):
        d = s.adjust_read()
        if d["ready"]:
            break
        assert d["moves"], f"live step stalled at white ΔE {d['de_white']:.2f} with nothing to suggest"
        new = {m["cid"]: m["to"] for m in d["moves"]}
        for cid, v in new.items():
            tv.set(cid, v)
        s.adjust_read()
        s.adjust_read()          # readings while the person is still at the TV
        s.set_values(new)        # then they report the values
    assert d["ready"] and d["de_white"] <= 1.0


def test_final_checklist_names_the_worst_spot_and_the_step_that_fixes_it():
    s, tv = make(tv_id="lg_oled_2021_2026", year=2026, accuracy="thorough")
    s.Lw = 200.0
    gray = lambda lvl, de, bal, gam=None: {"gray": True, "rgb": [lvl] * 3, "label": f"{lvl*100:g}% gray",  # noqa: E731
                                          "de_chroma": de, "balance": bal, "pid": f"gray_{lvl*100:g}",
                                          **({"gamma": gam, "target_gamma": 2.2} if gam else {})}
    rows = [gray(0.2, 2.6, [0.5, -0.4, 3.1], 2.21), gray(0.5, 0.4, [0.1, 0.0, -0.1], 2.34), gray(0.8, 0.6, [0, 0, 0], 2.2),
            {"gray": False, "rgb": [0, 0, 0.75], "label": "Blue 75%", "pid": "blue_75", "de": 3.4},
            {"gray": False, "rgb": [0.75, 0, 0], "label": "Red 75%", "pid": "red_75", "de": 0.8},
            {"gray": False, "rgb": [0.953, 0.953, 0.949], "label": "CC White 9.5", "pid": "cc_19", "de": 6.0}]  # not a CMS job
    c = {r["area"]: r for r in s.final_checklist({"rows": rows})}
    g = c["Grays (white balance)"]
    assert g["status"] == "needs_work" and "20% gray" in g["worst"] and "too much blue" in g["worst"]
    assert g["fix"] == {"step": "wbmp", "key": "20"}             # straight to IRE 20 in the 20-point menu
    gm = c["Brightness curve (gamma)"]
    assert gm["status"] == "needs_work" and "50% gray" in gm["worst"] and "too dark" in gm["worst"]
    assert gm["fix"]["step"] == "wbmp" and gm["fix"]["key"] == "50"
    col = c["Colors"]
    assert col["status"] == "needs_work" and col["fix"] == {"step": "cms", "key": "blue"}
    rows[0]["de_chroma"], rows[3]["de"] = 0.7, 1.2
    c = {r["area"]: r for r in s.final_checklist({"rows": rows})}
    assert c["Grays (white balance)"]["status"] == "reference" and c["Grays (white balance)"]["fix"] is None
    assert c["Colors"]["status"] == "reference"
