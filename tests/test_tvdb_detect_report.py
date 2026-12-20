import json
from pathlib import Path

import pytest

from nitpick.tvdb import TVDatabase, cms_style, wbmp_points
from nitpick.tvdetect import pick_profile, year_from_model

DB = TVDatabase()


@pytest.mark.parametrize("pid", [p["id"] for p in DB.list()])
def test_every_profile_year_loads(pid):
    years = next(p["years"] for p in DB.list() if p["id"] == pid)
    for y in years:
        prof = DB.get(pid, y)
        assert "wb2.r_gain" in prof.controls
        for m in prof.modes():
            prof.setup_items(m)
            prof.notes_for(m)
            assert prof.controls_for_mode(m)
        for c in prof.controls.values():
            assert c.min < c.max and c.path


def test_year_specific_facts():
    assert DB.get("samsung_2020_2026", 2020).controls.get("black_level") is None   # old black level removed
    assert wbmp_points(DB.get("samsung_2020_2026", 2020)) == []                    # Q90T-era: 2-point only
    assert len(wbmp_points(DB.get("samsung_2020_2026", 2023))) == 20
    assert DB.get("lg_oled_2021_2026", 2022).controls["backlight"].label == "OLED Light"
    assert "Pixel" in DB.get("lg_oled_2021_2026", 2025).controls["backlight"].label
    assert cms_style(DB.get("lg_oled_2020", 2020)) == "lch"
    assert "HDR Tone Mapping" not in [i["item"] for i in DB.get("samsung_2020_2026", 2021).setup_items("hdr10_movie")]
    assert "dv_movie" in DB.get("lg_oled_2021_2026", 2024).modes()
    assert "dv_movie" not in DB.get("samsung_2020_2026", 2024).modes()


def test_game_modes_flag_input_lag():
    for pid, y, m in [("samsung_2020_2026", 2024, "sdr_game"), ("lg_oled_2021_2026", 2024, "hdr10_game")]:
        assert any(i.get("lag") for i in DB.get(pid, y).setup_items(m))


def test_json_files_are_valid():
    for p in Path(__file__).parent.parent.joinpath("nitpick", "tvdb").glob("*.json"):
        json.loads(p.read_text())


@pytest.mark.parametrize("brand,name,year", [
    ("Samsung", "QN65Q90R", 2019), ("Samsung", "QN65QN90A", 2021), ("Samsung", "QE55Q80T", 2020),
    ("Samsung", "QN75QN90F", 2025), ("LG", "OLED55CXPUA", 2020), ("LG", "OLED65C1PUB", 2021), ("LG", "OLED77G4WUA", 2024)])
def test_model_year_from_name(brand, name, year):
    assert year_from_model(brand, name) == year
    assert pick_profile(DB, brand, year)[1] == year


def test_report_builds():
    from tests_helpers import make_session
    from nitpick.report import build_report
    s, tv = make_session()
    s.run_step("baseline")
    s.run_step("verify")
    html = build_report(s)
    assert "<svg" in html and "Accuracy" in html and "Panel quality" in html


def test_hgig_classify_and_advice():
    from nitpick.gaming import classify, advice
    hg = classify([(n, min(n, 750.0)) for n in (100, 200, 400, 600, 800, 1000, 1500, 2000, 4000, 10000)])
    assert hg["behavior"] == "hgig" and hg["clip_nits"] == 750
    tm = classify([(n, 750 * (1 - 2.718 ** (-n / 600))) for n in (100, 200, 400, 600, 800, 1000, 1500, 2000, 4000, 10000)])
    assert tm["behavior"] == "tonemap"
    dy = classify([(n, min(n * 1.4, 900)) for n in (100, 200, 400, 600, 800, 1000, 1500, 2000, 4000, 10000)])
    assert dy["behavior"] == "dynamic"
    from tests_helpers import make_session
    s, _ = make_session("lg_oled_2021_2026", 2024, "hdr10_game")
    a = advice(s, "accurate", "slider", "Some Game")
    assert a["choice"] == "hgig" and "Tone Mapping Compensation" in a["steps"][0]["text"] and a["search_url"]
    assert advice(s, "accurate", "none")["choice"] == "static"
    assert advice(s, "punchy", "system")["choice"] == "dynamic"
    s2, _ = make_session("samsung_2019", 2019, "hdr10_game")
    assert advice(s2, "accurate", "system")["choice"] == "static"   # no HGiG on 2019


def test_gaming_step_runs_on_sim():
    from tests_helpers import make_session
    from nitpick.virtualtv import VirtualTV
    from nitpick.meter import SimulatedMeter
    from nitpick.patterns import SimPattern
    s, tv = make_session("lg_oled_2021_2026", 2024, "hdr10_game")
    tv2 = VirtualTV(hdr=True)
    s.meter, s.pattern = SimulatedMeter(tv2), SimPattern(tv2)
    assert any(x["id"] == "gaming" and x["recommended"] for x in s.available_steps())
    r = s.run_step("gaming")
    assert r["behavior"] in ("tonemap", "hgig") and r["peak_nits"] > 500


def test_usb_step_plan_and_snap():
    from nitpick.patternfiles import step_plan, canonical_patches, _nearest
    pl = step_plan("sdr")
    assert "05 White balance 2-point" in pl and pl["05 White balance 2-point"][0] == "gray_30"
    files = {p.pid: {} for p in canonical_patches("hdr10")}
    assert _nearest("gray_29.53", files) in files


def test_bad_user_profile_file_is_skipped(tmp_path):
    """A stray file in the profile folder must not stop the app from opening."""
    from nitpick.tvdb import TVDatabase
    (tmp_path / "no_id.json").write_text('{"brand": "LG"}')
    (tmp_path / "a_list.json").write_text("[1, 2]")
    db = TVDatabase(extra_dirs=[tmp_path])
    assert {"lg_oled_2021_2026", "samsung_2020_2026"} <= {t["id"] for t in db.list()}


def test_lg_model_name_gives_the_year_and_panel_type():
    from nitpick.tvdetect import panel_from_model, year_from_model
    cases = {"OLED55C5PUA.AUS": (2025, "woled"), "OLED77C6HUA": (2026, "woled_tandem"),
             "OLED65C6AUA": (2026, "woled"), "OLED65G5WUA": (2025, "woled_tandem"), "OLED55B4PUA": (2024, "woled")}
    for model, want in cases.items():
        assert (year_from_model("LG", model), panel_from_model("LG", model)) == want, model
