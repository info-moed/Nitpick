"""Stop, meter check, correction discovery and resume – through the same App the window and MCP use."""
import time

import numpy as np
import pytest

from nitpick.meter import correction_kind, find_corrections
from nitpick.meter import SimulatedMeter
from nitpick.server import App, sessions_dir
from nitpick.workflow import Stopped


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))  # sessions and autosaves land here
    a = App(simulate=True)
    a.start_session({"tv_id": "samsung_2019", "year": 2019, "mode": "sdr_movie", "accuracy": "quick"})
    return a


def wait(app, timeout=30):
    end = time.time() + timeout
    while app.job.get("state") == "running" and time.time() < end:
        time.sleep(0.05)
    return app.job["state"]


def test_stop_ends_a_sweep_and_keeps_nothing(app):
    app.session.acc = dict(app.session.acc, settle=0.2)   # slow enough to stop mid-sweep
    app.run_job("baseline")
    time.sleep(0.5)
    app.stop_job()
    assert wait(app, 5) == "stopped"
    assert "baseline" not in app.session.snapshots       # a partial sweep must not become the baseline


def test_stop_releases_a_step_waiting_for_the_person(app):
    app.run_job("uniformity", 3)                           # waits for "move the meter to position 1"
    for _ in range(100):
        if app.prompt:
            break
        time.sleep(0.02)
    assert app.prompt
    app.stop_job()
    assert wait(app, 5) == "stopped"
    app.run_job("metercheck")                              # and the next run isn't stopped by the old Stop
    assert wait(app) == "done"


def test_meter_check_passes_on_a_good_setup_and_catches_a_meter_off_the_screen(app):
    app.run_job("metercheck")
    assert wait(app) == "done" and app.job["result"]["passed"], app.job["result"].get("problems")
    app.sim_tv.current_XYZ = lambda: (0.01, 0.01, 0.01)    # meter lying on the table
    app.run_job("metercheck")
    assert wait(app) == "done"
    res = app.job["result"]
    assert not res["passed"] and "barely sees any light" in res["problems"][0]


def test_corrections_are_found_and_matched_to_the_panel(tmp_path):
    def ccss(name, display, tech=""):
        (tmp_path / name).write_text(f'CCSS\nDESCRIPTOR "x"\nDISPLAY "{display}"\nTECHNOLOGY "{tech}"\n')
    ccss("lg.ccss", "LG OLED TV", "WOLED")
    ccss("sam.ccss", "Samsung QLED", "Quantum Dot LED")
    ccss("qdo.ccss", "Samsung S95", "QD-OLED")
    ccss("crt.ccss", "Old CRT", "CRT")
    (tmp_path / "notes.txt").write_text("ignore me")
    found = {c["name"]: c["kind"] for c in find_corrections([str(tmp_path)])}
    assert found == {"LG OLED TV": "woled", "Samsung QLED": "qd_lcd", "Samsung S95": "qdoled", "Old CRT": None}
    assert correction_kind("QD-OLED") == "qdoled" and correction_kind("WOLED (WRGB)") == "woled"
    # the real wording of the corrections Calibrite PROFILER ships (imported with oeminst)
    assert correction_kind("EDR for OLED created with primaries R, G, B, White LED OLED") == "woled"
    assert correction_kind("WLED AC LG Samsung LCD White LED IPS") == "wled"  # LED-backlit LCD TVs
    assert correction_kind("LG G5 Primary RGB Tandem WOLED") == "woled_tandem"  # newer stack, its own spectrum
    assert correction_kind("Addition of Dell ... RG-Phosphor Family EDR LCD RG Phosphor") is None  # not quantum dot


def test_resume_restores_results_values_and_what_was_learned(app):
    for step in ("baseline", "wb2"):
        app.run_job(step)
        assert wait(app) == "done"
    s = app.session
    for sv in s.solvers.values():  # stand-in for several rounds of learning this TV
        sv.J, sv.updates = sv.J * 1.7, 3
    app.run_job("metercheck")      # any finished step autosaves
    assert wait(app) == "done"
    learned = {k: v.J.tolist() for k, v in s.solvers.items()}
    saved = sorted(p.name for p in sessions_dir().glob("autosave-*.json"))
    assert saved                                           # autosaved after each step
    listed = app.saved_sessions()
    assert listed[0]["name"] == saved[-1] and {"baseline", "wb2", "metercheck"} <= set(listed[0]["steps_done"])

    b = App(simulate=True)                                 # e.g. the next day
    st = b.start_session({"resume": saved[-1], "tv_id": "lg_oled_2021_2026", "mode": "hdr10_movie"})
    assert st["settings"]["tv_id"] == "samsung_2019" and st["settings"]["mode"] == "sdr_movie"  # the file wins
    r = b.session
    assert r.values == s.values and r.Lw == pytest.approx(s.Lw)
    assert set(r.results) == set(s.results) and "baseline" in r.snapshots and r.history == s.history
    assert b.session_started == app.session_started          # keeps autosaving into the same file
    b.run_job("wb2")                                        # the solver picks up what it learned
    assert wait(b) == "done"
    for k, sv in r.solvers.items():  # TV unchanged since the save: each one in use came from the file, not the priors
        assert sv.updates == s.solvers[k].updates and np.allclose(sv.J, learned[k])
    assert set(map(repr, s.solvers)) == set(map(repr, r.solvers)) | set(r._saved_solvers)  # the rest wait for their step


def test_panel_type_picks_the_correction_and_how_the_panel_is_treated(tmp_path, monkeypatch):
    from nitpick import server
    from nitpick.meter import best_correction
    from nitpick.patterns import SimPattern
    from nitpick.virtualtv import VirtualTV
    monkeypatch.setenv("HOME", str(tmp_path))
    argyll = tmp_path / "Library/Application Support/ArgyllCMS"
    argyll.mkdir(parents=True)
    for name, disp, tech in (("OLEDFamily_20Jul12", "EDR for OLED created with primaries R, G, B, White", "LED OLED"),
                             ("WLEDFamily_07Feb11", "WLED AC LG Samsung", "LCD White LED IPS"),
                             ("CRT", "Hitachi CM2112MET", "CRT")):
        (argyll / f"{name}.ccss").write_text(f'CCSS\nORIGINATOR "X-Rite"\nDISPLAY "{disp}"\nTECHNOLOGY "{tech}"\n')
    cs = find_corrections([str(argyll)])
    assert best_correction("woled", cs)["exact"] and best_correction("woled", cs)["label"].startswith("X-Rite OLED family")
    t = best_correction("woled_tandem", cs)
    assert t["path"].endswith("OLEDFamily_20Jul12.ccss") and not t["exact"]   # closest, and says so
    assert best_correction("lcd", cs)["path"].endswith("WLEDFamily_07Feb11.ccss")
    assert best_correction("qdoled", cs) is None and best_correction("qd_lcd", cs) is None  # none installed: honest

    used = {}
    monkeypatch.setattr(server, "open_meter", lambda mc: (used.__setitem__("cfg", mc), SimulatedMeter(VirtualTV()))[1])
    app = App(simulate=False, mac_patterns=lambda d: SimPattern(VirtualTV()))
    st = app.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_movie", "panel": "woled_tandem",
                            "display_id": 1})
    assert used["cfg"].correction.endswith("OLEDFamily_20Jul12.ccss")       # applied without being asked
    assert st["settings"]["panel"] == "woled_tandem" and app.session.profile.is_oled
    app.start_session({"tv_id": "samsung_2020_2026", "year": 2024, "mode": "sdr_movie", "panel": "qdoled", "display_id": 1})
    assert app.session.profile.is_oled and used["cfg"].correction is None    # Samsung QD-OLED: OLED handling, no file yet
    app.start_session({"tv_id": "samsung_2020_2026", "year": 2024, "mode": "sdr_movie", "panel": "lcd", "display_id": 1,
                       "correction": "/my/own.ccss"})
    assert used["cfg"].correction == "/my/own.ccss" and not app.session.profile.is_oled   # a hand-picked file wins


def test_correction_follows_panel_type_year_and_brand(tmp_path):
    """The set scripts/import_corrections.py installs: one measured TV per panel type and year."""
    from nitpick.meter import best_correction
    sets = [("LG 77C6H (2026)", "WOLED Primary RGB Tandem", "CR-300 2nm"), ("LG G5 (2025)", "WOLED Primary RGB Tandem", "JETI"),
            ("LG B6 (2026)", "WRGB OLED (WOLED)", "JETI"), ("LG C5 (2025)", "WRGB OLED (WOLED)", "JETI"),
            ("LG C4 (2024)", "WRGB OLED (WOLED)", "CR-250"), ("Samsung 77S90F with LG panel (2025)", "WRGB OLED (WOLED)", "Hera"),
            ("Samsung 77S95H (2026)", "QD-OLED", "CR-300"), ("Samsung S95D (2024)", "QD-OLED", "CR-250"),
            ("Samsung QN90F (2025)", "Quantum dot LCD", "JETI"), ("Samsung QN90D (2024)", "Quantum dot LCD", "JETI"),
            ("Samsung QN90B (2022)", "Quantum dot LCD", "JETI"), ("LG QNED80", "LG QNED (KSF phosphor LED)", "JETI"),
            ("LG NANO86 (2020)", "White LED LCD", "CR-250"), ("Samsung DU7200 (2024)", "White LED LCD", "CR-250")]
    for i, (disp, tech, ref) in enumerate(sets):
        (tmp_path / f"f{i}.ccss").write_text(f'CCSS\nORIGINATOR "pack"\nDISPLAY "{disp}"\nTECHNOLOGY "{tech}"\nREFERENCE "{ref}"\n')
    (tmp_path / "OLEDFamily_20Jul12.ccss").write_text('CCSS\nORIGINATOR "X-Rite"\nDISPLAY "EDR for OLED created with primaries R, G, B, White"\n')
    cs = find_corrections([str(tmp_path)])
    pick = lambda panel, year, brand: best_correction(panel, cs, year, brand)["name"]  # noqa: E731
    assert pick("woled_tandem", 2026, "LG") == "LG 77C6H (2026)"      # an exact match
    assert pick("woled_tandem", 2025, "LG") == "LG G5 (2025)"
    assert pick("woled", 2026, "LG") == "LG B6 (2026)"                # 42–65" C6 / B6: classic panel, measured file
    assert pick("woled", 2024, "LG") == "LG C4 (2024)"                # not the generic X-Rite family
    assert pick("woled", 2025, "Samsung") == "Samsung 77S90F with LG panel (2025)"
    assert pick("woled", 2024, "Samsung") == "LG C4 (2024)"           # same LG panel generation beats brand
    assert pick("qdoled", 2026, "Samsung") == "Samsung 77S95H (2026)"
    assert pick("qd_lcd", 2023, "Samsung") == "Samsung QN90D (2024)"  # no 2023 file: the newer neighbour
    assert pick("qd_lcd", 2026, "Samsung") == "Samsung QN90F (2025)"
    assert pick("lg_qned", 2025, "LG") == "LG QNED80"
    assert pick("lcd", 2019, "Samsung") == "Samsung DU7200 (2024)"    # LCD: brand first (different backlights)
    assert pick("lcd", 2024, "LG") == "LG NANO86 (2020)"
    assert best_correction("woled_tandem", cs, 2026, "LG")["exact"]
    assert correction_kind("Samsung 77S95H RGB QD-OLED Penta Tandem") == "qdoled"


def test_diagnostics_zip_has_the_details_and_no_home_path_or_account_name(app, tmp_path):
    import getpass
    import zipfile
    logs = tmp_path / "Library/Logs"
    logs.mkdir(parents=True)
    (logs / "Nitpick.log").write_text(f"opened {tmp_path}/Movies/x.mp4 as {getpass.getuser()}\n")
    app.run_job("metercheck")
    assert wait(app) == "done"
    with zipfile.ZipFile(app.diagnostics()) as z:
        names = set(z.namelist())
        assert {"about.json", "session.json", "displays.json", "corrections.json", "meter-transcript.txt",
                "Nitpick.log"} <= names
        everything = "".join(z.read(n).decode() for n in names)
    assert str(tmp_path) not in everything and getpass.getuser() not in everything
    assert "~/Movies/x.mp4 as user" in everything and '"metercheck"' in everything


def test_meter_check_ab_shows_how_far_other_corrections_move_white(tmp_path):
    import sys
    sys.path.insert(0, "tests")
    from test_closed_loop import make

    from nitpick.meter import Reading, comparison_corrections
    s, tv = make()
    base = s.meter

    class TwoFilterMeter:  # a real meter's reading changes with the correction file it was opened with
        name = "stand-in"

        def read(self):
            return base.read()

        def read_with_corrections(self, paths):
            out = []
            for p in paths:
                X, Y, Z = base.read().XYZ
                out.append(Reading((X, Y, Z * 1.06)) if p else Reading((X * 1.03, Y, Z)))  # bluer / redder white
            return out
    s.meter = TwoFilterMeter()
    s.ab_corrections = [("Classic WOLED: LG C5 (2025)", "/c5.ccss"), ("No correction", None)]
    res = s.run_step("metercheck")
    assert res["passed"], res["problems"]
    ab = {a["label"]: a for a in res["correction_ab"]}
    assert ab["Classic WOLED: LG C5 (2025)"]["de"] > 0.5 and ab["No correction"]["de"] > 0.5
    assert abs(ab["Classic WOLED: LG C5 (2025)"]["dY_pct"]) < 1   # color shift, not brightness

    cs = [{"path": "/77c6h", "kind": "woled_tandem", "label": "LG 77C6H (2026)", "year": 2026, "brand": "LG"},
          {"path": "/b6", "kind": "woled", "label": "LG B6 (2026)", "year": 2026, "brand": "LG"},
          {"path": "/oledfam", "kind": "woled", "label": "X-Rite OLED family", "family": True},
          {"path": "/qn90f", "kind": "qd_lcd", "label": "Samsung QN90F (2025)", "year": 2025, "brand": "Samsung"}]
    assert comparison_corrections("woled_tandem", "/77c6h", cs, 2026, "LG") == [
        ("Classic WOLED: LG B6 (2026)", "/b6"), ("No correction", None)]
    assert comparison_corrections("woled", "/b6", cs, 2026, "LG") == [
        ("Generic: X-Rite OLED family", "/oledfam"), ("No correction", None)]
    assert comparison_corrections("qd_lcd", "/qn90f", cs, 2025, "Samsung") == [("No correction", None)]
    assert comparison_corrections("qd_lcd", None, cs, 2025, "Samsung") == []   # nothing applied: nothing to compare


def test_a_failure_stops_the_step_saves_diagnostics_and_is_in_the_log(app):
    import zipfile

    from nitpick import log as logmod
    from nitpick.meter import MeterError
    logmod.set_verbose(True)
    n = {"reads": 0}
    real = app.session.meter.read

    def flaky():
        n["reads"] += 1
        if n["reads"] > 3:
            raise MeterError("Instrument didn't respond (USB unplugged?)")
        return real()
    app.session.meter.read = flaky
    app.run_job("baseline")
    assert wait(app) == "error" and "Instrument didn't respond" in app.job["error"]
    assert n["reads"] == 6                                             # the failing reading was tried three times
    assert app.job["diagnostics"].endswith(".zip")
    with zipfile.ZipFile(app.job["diagnostics"]) as z:
        assert "Instrument didn't respond" in z.read("recent-log.txt").decode()
    problems = logmod.recent(50, problems_only=True)
    assert any("step baseline failed" in line for line in problems)
    assert any("Traceback" in line for line in logmod.recent(400))     # the full traceback is logged
    assert any("measured " in line for line in logmod.recent(400))     # verbose: every measurement
    logmod.set_verbose(False)
    assert not logmod.verbose()


def test_every_profile_year_mode_and_accuracy_can_start(tmp_path, monkeypatch):
    """Samsung 2020 has no multipoint at all, which used to crash Quick and Standard."""
    from nitpick.workflow import ACCURACY
    monkeypatch.setenv("HOME", str(tmp_path))
    a = App(simulate=True)
    for t in a.db.list():
        for year in t["years"] or [None]:
            for mode in a.db.get(t["id"], year).modes():
                for acc in ACCURACY:
                    assert a.start_session({"tv_id": t["id"], "year": year, "mode": mode, "accuracy": acc})["active"]


def test_a_continued_session_keeps_its_panel_correction_and_tv_name(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    a = App(simulate=True)
    a.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_movie", "accuracy": "quick",
                     "panel": "woled_tandem", "tv_name": "Den room"})
    a.session.save(str(sessions_dir() / "kept.json"))
    assert not list(sessions_dir().glob("*.tmp"))
    a.start_session({"resume": "kept.json", "panel": "qd_lcd", "tv_name": "Kitchen"})   # the form shows another TV
    assert a.session.s.panel == "woled_tandem" and a.tv_name == "Den room"


def test_one_misread_is_read_again_and_stop_is_not_retried(app):
    from nitpick.meter import MeterError
    real, calls = app.session.meter.read, []

    def flaky():
        calls.append(1)
        if len(calls) == 5:
            raise MeterError("Sample read failed due to misread")
        return real()
    app.session.meter.read = flaky
    assert app.session.run_step("baseline")["summary"]["n"] > 10      # the sweep survived
    def gone():
        calls.append(1)
        app.session.stop_flag.set()                                    # Stop pressed while the meter hangs
        raise MeterError("Stopped while waiting for the meter")
    del calls[:]
    app.session.meter.read = gone
    with pytest.raises(Stopped):
        app.session.run_step("wb2")
    assert len(calls) == 1


def test_a_bright_patch_that_reads_no_light_says_so(app):
    from nitpick.meter import MeterError, Reading
    real, calls = app.session.meter.read, []

    def dark_only():   # an OLED whose darkest steps read exactly 0: that is black crush, not a missing patch
        r = real()
        return Reading((0.0, 0.0, 0.0)) if r.XYZ[1] < 3 else r
    app.session.meter.read = dark_only
    assert any("crushed" in m for m in app.session.run_step("levels")["messages"])

    def zero():
        calls.append(1)
        return Reading((0.0, 0.0, 0.0))
    app.session.meter.read = zero
    with pytest.raises(MeterError, match="read no light"):
        app.session.run_step("baseline")
    assert len(calls) == 3                                             # at the first patch (white), not after the sweep
    for step in ("wb2", "adjust"):
        with pytest.raises(MeterError, match="read no light"):
            app.session.run_step(step)
    assert app.session.run_step("metercheck")["problems"]              # the meter check explains it itself


def test_a_new_session_waits_for_the_running_step_and_steps_need_a_session(app, tmp_path):
    app.session.acc = dict(app.session.acc, settle=0.2)
    app.run_job("baseline")
    with pytest.raises(RuntimeError, match="Stop it first"):
        app.start_session({"tv_id": "samsung_2019", "year": 2019, "mode": "sdr_movie"})
    app.stop_job()
    assert wait(app) == "stopped"
    app.session = None
    for call in (lambda: app.run_job("baseline"), app.start_live):
        with pytest.raises(RuntimeError, match="Start a session first"):
            call()


def test_home_ends_the_session_but_not_while_measuring(app):
    app.session.acc = dict(app.session.acc, settle=0.2)
    app.run_job("baseline")
    with pytest.raises(RuntimeError, match="Stop it first"):
        app.end_session()
    app.stop_job()
    assert wait(app) == "stopped"
    app.end_session()
    assert app.session is None and not app.session_state()["active"] and app.job["state"] == "idle"


def test_a_warm_tv_finishes_warm_up_after_a_steady_minute(app, monkeypatch):
    import nitpick.workflow as wf
    app.session.meter.noise = 0
    monkeypatch.setattr(app.session.stop_flag, "wait", lambda s: None)   # no real waiting between readings
    res = app.session.run_warmup(minutes=15)
    assert len(res["series"]) == wf.Session.WARM_STEADY


def test_the_automatic_run_can_skip_warm_up(tmp_path, monkeypatch):
    from nitpick import lgtv
    import tests.test_lgtv as T
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(lgtv, "LGTV", T.FakeLGTV)
    T.FakeLGTV.tv = {"pictureMode": "expert1"}
    a = App(simulate=True)
    a.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_movie", "accuracy": "thorough"})
    a.lgtv = T.FakeLGTV("192.168.1.40", 2026, tmp_path / "k")
    seen = []
    monkeypatch.setattr(a.session, "run_step", lambda step, key=None, progress=None: seen.append(step) or {"passed": True})
    a.skip_warmup = True
    a.auto_calibrate()
    assert "warmup" not in seen and seen[0] == "baseline"


def test_nitpick_asks_for_hdr_and_carries_on_by_itself_once_it_is_on(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    screens = [{"id": 5, "name": "LG TV", "builtin": False, "hdr_enabled": False}]
    a = App(simulate=False, list_displays=lambda: screens)
    assert not a.hdr_wait(5, True)["ok"] and a.prompt["kind"] == "hdr" and "LG TV" in a.prompt["message"]
    asked = a.prompt
    assert not a.hdr_wait(5, True)["ok"] and a.prompt is asked      # asked once, not again every second
    screens[0]["hdr_enabled"] = True                                # the person turned it on
    assert a.hdr_wait(5, True)["ok"] and a.prompt is None
    assert not a.hdr_wait(5, False)["ok"] and a.prompt["on"] is False   # back to SDR: asks to turn it off
