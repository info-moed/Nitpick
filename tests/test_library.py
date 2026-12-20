"""My TVs: finished calibrations saved under the TV's name with every setting, and re-check reminders."""
import time

import pytest

from nitpick import library
from nitpick.library import DAY


@pytest.fixture
def app(tmp_path, monkeypatch):
    from nitpick.server import App
    monkeypatch.setenv("HOME", str(tmp_path))
    return App(simulate=True)


def finish(app, mode="sdr_movie", name="Den room", **extra):
    app.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": mode, "accuracy": "quick",
                       "panel": "woled_tandem", "tv_name": name, **extra})
    for step in ("baseline", "verify"):
        app.run_job(step)
        for _ in range(600):
            if app.job["state"] != "running":
                break
            time.sleep(0.05)
        assert app.job["state"] == "done", app.job.get("error")
    return app.job


def test_finishing_saves_every_setting_under_the_tv_name(app):
    job = finish(app)
    assert job["saved_to"] == "Den room"
    [tv] = library.summary()
    assert tv["name"] == "Den room" and tv["year"] == 2026 and tv["panel"] == "woled_tandem"
    [cal] = tv["calibrations"]
    assert cal["mode"] == "sdr_movie" and cal["picture_mode"] and cal["score_after"] is not None
    assert len(cal["settings"]) == len(app.session.controls)                    # all of them, with menu paths
    assert all(s["path"] for s in cal["settings"]) and cal["report"].endswith(".html")
    assert {c["area"] for c in cal["checklist"]} >= {"Grays (white balance)", "Colors"}
    assert tv["status"]["state"] == "ok"

    finish(app, mode="hdr10_game", name="den ROOM")                             # same TV, any capitalization
    [tv] = library.summary()
    assert sorted(c["mode"] for c in tv["calibrations"]) == ["hdr10_game", "sdr_movie"]
    finish(app, name="Kitchen")
    assert sorted(t["name"] for t in library.summary()) == ["Den room", "Kitchen"]


def test_recheck_reminders_follow_panel_type_and_history():
    t0 = 1_800_000_000
    oled = {"display_tech": "woled", "calibrations": [{"date": t0}]}
    assert library.status(oled, t0 + 30 * DAY)["state"] == "ok"
    assert library.status(oled, t0 + 80 * DAY)["state"] == "soon"                # within two weeks of 90 days
    assert library.status(oled, t0 + 91 * DAY)["state"] == "due"                 # new OLED: re-check at ~3 months
    oled["calibrations"].append({"date": t0 + 91 * DAY})
    assert library.status(oled, t0 + 200 * DAY)["state"] == "ok"                 # after that every ~6 months
    assert library.status(oled, t0 + 274 * DAY)["state"] == "due"
    lcd = {"display_tech": "lcd_miniled", "calibrations": [{"date": t0}]}
    assert library.status(lcd, t0 + 150 * DAY)["state"] == "ok"                  # LCDs drift less
    assert library.status(lcd, t0 + 183 * DAY)["state"] == "due"
    assert library.status({"calibrations": []})["state"] == "none"
    evening = {"display_tech": "woled", "calibrations": [{"date": t0}, {"date": t0 + 3600}]}   # SDR then HDR
    assert library.status(evening, t0 + 91 * DAY)["state"] == "due"              # still the 3-month break-in check


def test_recheck_starts_from_the_saved_settings_not_the_defaults(app):
    finish(app)
    saved = {s["cid"]: s["value"] for s in library.summary()[0]["calibrations"][0]["settings"]}
    app.session.set_values({"wb2.r_gain": -7, "wbmp.20.b": 4})   # as if the person had calibrated these
    library.record(app.session, "Den room")
    finish(app)                                                  # Re-check this mode: a new session, final check only
    cals = library.summary()[0]["calibrations"]
    last = {s["cid"]: s["value"] for s in cals[-1]["settings"]}
    assert last["wb2.r_gain"] == -7 and last["wbmp.20.b"] == 4 and last != saved


def test_rename_and_remove(app):
    finish(app)
    finish(app, name="Kitchen")
    den = next(t for t in library.summary() if t["name"] == "Den room")
    with pytest.raises(ValueError, match="already a TV called"):
        library.rename(den["id"], "kitchen")
    library.rename(den["id"], "Basement")
    assert sorted(t["name"] for t in library.summary()) == ["Basement", "Kitchen"]
    library.delete(den["id"])
    assert [t["name"] for t in library.summary()] == ["Kitchen"]
    assert not library.path().with_suffix(".tmp").exists()                       # written via a temporary file


def test_demo_tvs_and_sessions_stay_apart_from_real_ones(app):
    from nitpick.server import App, sessions_dir
    finish(app, name="Living room")                       # a Demo Mode run
    assert library.path().name == "tvs-demo.json" and sessions_dir().name == "sessions-demo"
    real = App(simulate=False)
    assert library.summary() == [] and real.saved_sessions() == []
    assert library.last_settings("Living room", "sdr_movie") == {}
    real.simulate = True                                  # the Demo Mode switch in the menu
    assert [t["name"] for t in library.summary()] == ["Living room"]


def test_a_damaged_my_tvs_file_is_set_aside_not_overwritten(app):
    library.path().parent.mkdir(parents=True, exist_ok=True)
    library.path().write_text('{"tvs": [', encoding="utf-8")
    assert library.load() == {"tvs": []}
    assert library.path().with_name(library.path().name + ".bad").read_text(encoding="utf-8") == '{"tvs": ['


def test_the_plugged_in_tv_is_recognised_by_its_edid(app):
    cal = [{"date": 1.0, "mode": "sdr_movie", "settings": []}]
    library.save({"tvs": [{"id": "a", "name": "Den room", "brand": "LG", "year": 2025, "edid": ["fp-den"], "calibrations": cal},
                          {"id": "b", "name": "Kitchen", "brand": "LG", "year": 2025, "edid": ["fp-kitchen"], "calibrations": cal}]})
    tv = lambda fp, year=2025: [{"brand": "LG", "edid_id": fp, "edid_year": year, "model_year": None}]  # noqa: E731
    assert library.by_edid(tv("fp-kitchen"))["name"] == "Kitchen"
    assert library.by_edid(tv("fp-new")) is None                     # two LG 2025 sets: a guess would be wrong
    library.save({"tvs": [{"id": "a", "name": "Den room", "brand": "LG", "year": 2025, "calibrations": cal}]})
    assert library.by_edid(tv("fp-new"))["name"] == "Den room"       # saved before fingerprints: the only one
    assert library.by_edid(tv("fp-new", 2023)) is None


def test_the_summary_shows_before_and_after_per_mode_and_what_changed(app):
    from nitpick import summary
    from nitpick.server import sessions_dir
    finish(app)                                            # the demo TV, deliberately off target
    app.session.set_values({"wb2.r_gain": -9})            # a change between the starting point and the final check
    for step in ("verify",):
        app.run_job(step)
        while app.job["state"] == "running":
            time.sleep(0.05)
    tv = library.summary()[0]
    rows = list(__import__("csv").DictReader(summary.to_csv(tv, sessions_dir()).splitlines()))
    score = next(r for r in rows if r["kind"] == "score")
    assert score["before"] and score["after"] and score["change"][0] in "+-"
    gray = next(r for r in rows if r["item"].startswith("Gray error, average"))
    assert gray["before"] and gray["after"] and gray["change"].endswith(("better", "worse", "same"))
    red = next(r for r in rows if r["kind"] == "setting" and r["item"] == "Red High")
    assert (red["before"], red["after"], red["change"]) == ("0", "-9", "-9")   # from the TV's starting value
    assert all(r["menu_path"] for r in rows if r["kind"] == "setting")
    page = summary.to_html(tv, sessions_dir())
    assert "Accuracy before and after" in page and "What Nitpick changed" in page
