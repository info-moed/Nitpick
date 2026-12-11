"""LG network control: setting names and multipoint positions per year, and connect → set on TV → restore
against a stand-in TV that keeps its picture settings the way an LG reports them (strings and int arrays)."""
import copy
import json

import pytest

from nitpick import lgtv
from nitpick.lgtv import P22, P24, setting_for, settings_from, values_from


def test_setting_names_and_positions_follow_the_tv_year():
    assert setting_for("wbmp.20.b", 2026) == ("whiteBalanceBlue", P24.index(20))   # 24-point (1, 2, 3, 5 …)
    assert setting_for("wbmp.20.b", 2025) == ("whiteBalanceBlue", P22.index(20))   # 22-point (2.5, 5, 7.5 …)
    assert setting_for("wbmp.2.5.r", 2025) == ("whiteBalanceRed", 0)
    assert setting_for("wbmp.1.g", 2026) == ("whiteBalanceGreen", 0)
    assert setting_for("wbmp.1.g", 2025) is None                                   # no 1 IRE point on a 2025 set
    assert setting_for("cms.blue.hue", 2026) == ("colorManagementHueBlue", None)   # the menu's "Tint"
    assert setting_for("cms.red.lum", 2026) == ("colorManagementLuminanceRed", None)
    assert setting_for("wb2.r_gain", 2026) == ("whiteBalanceRedGain", None)
    assert setting_for("wb2.b_offset", 2026) == ("whiteBalanceBlueOffset", None)
    assert setting_for("black_level", 2026) == ("brightness", None)
    assert setting_for("backlight", 2026) == ("backlight", None)
    assert setting_for("gamma", 2026) is None                                      # a named choice, not a number


def test_settings_round_trip_like_lg_sends_them():
    current = {"whiteBalanceBlue": [0] * 24, "whiteBalanceRedGain": "0"}
    out = settings_from({"wbmp.20.b": 3, "wbmp.100.b": -2, "wb2.r_gain": -7, "cms.blue.hue": 2}, current, 2026)
    assert out["whiteBalanceBlue"][P24.index(20)] == 3 and out["whiteBalanceBlue"][-1] == -2
    assert out["whiteBalanceRedGain"] == "-7" and out["colorManagementHueBlue"] == "2"   # single values as strings
    assert out["whiteBalanceMethod"] == "24"                                         # shows the menu you'd use
    back = values_from(out, ["wbmp.20.b", "wbmp.100.b", "wb2.r_gain", "cms.blue.hue"], 2026)
    assert back == {"wbmp.20.b": 3, "wbmp.100.b": -2, "wb2.r_gain": -7, "cms.blue.hue": 2}


class FakeLGTV(lgtv.LGTV):
    """No network: one shared 'TV' dict, as get_picture_settings / set_settings would see it."""
    tv = {}
    ignores = set()   # settings this TV's firmware silently drops

    def connect(self):
        self.model = "OLED77C6HUA"
        return {"model": self.model}

    def read_settings(self, keys):
        return {k: copy.deepcopy(self.tv[k]) for k in keys if k in self.tv}

    def _send(self, settings):
        self.tv.update(copy.deepcopy({k: v for k, v in settings.items() if k not in self.ignores}))


@pytest.fixture
def app(tmp_path, monkeypatch):
    from nitpick.server import App
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(lgtv, "LGTV", FakeLGTV)
    monkeypatch.setattr(lgtv.time, "sleep", lambda s: None)
    FakeLGTV.ignores = set()
    FakeLGTV.tv = {"whiteBalanceRed": [0] * 24, "whiteBalanceGreen": [0] * 24, "whiteBalanceBlue": [1] * 24,
                   "whiteBalanceRedGain": "4", "whiteBalanceGreenGain": "0", "whiteBalanceBlueGain": "-3",
                   "whiteBalanceRedOffset": "0", "whiteBalanceGreenOffset": "0", "whiteBalanceBlueOffset": "0",
                   "backlight": "80", "contrast": "85", "brightness": "50", "whiteBalanceMethod": "2", "pictureMode": "expert1",
                   **{f"colorManagement{c}{k}": "0" for c in ("Red", "Green", "Blue", "Cyan", "Magenta", "Yellow")
                      for k in ("Hue", "Saturation", "Luminance")}}
    a = App(simulate=True)
    a.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_movie", "panel": "woled_tandem"})
    return a


def test_connect_reads_the_tv_set_on_tv_then_restore(app):
    before = copy.deepcopy(FakeLGTV.tv)
    r = app.lgtv_connect("192.168.1.40")
    s = app.session
    assert r["model"] == "OLED77C6HUA" and r["read"] > 60 and r["backup"].endswith(".json")
    assert s.values["wb2.r_gain"] == 4 and s.values["backlight"] == 80 and s.values["wbmp.20.b"] == 1  # the TV's

    res = s.run_step("wb2")
    moves = res["suggestion"]["moves"]
    assert moves
    app.lgtv_apply("wb2", moves)
    for m in moves:                                            # the TV now holds exactly the suggested values
        name, _ = setting_for(m["cid"], 2026)
        assert FakeLGTV.tv[name] == str(m["to"])
    assert FakeLGTV.tv["whiteBalanceMethod"] == "2"
    assert "retest" in s.run_step("wb2")                         # recorded like pressing the remote: re-test works

    app.lgtv_apply("wbmp", [{"cid": "wbmp.20.b", "to": 5, "label": "IRE 20 Blue", "text": "", "path": ""}], "20")
    assert FakeLGTV.tv["whiteBalanceBlue"][P24.index(20)] == 5 and FakeLGTV.tv["whiteBalanceBlue"][0] == 1
    assert FakeLGTV.tv["whiteBalanceMethod"] == "24"

    app.lgtv_restore()
    assert FakeLGTV.tv == before                                 # everything back as the TV had it
    assert s.values["wb2.r_gain"] == 4 and s.values["wbmp.20.b"] == 1


def test_a_setting_the_tv_ignores_is_an_error_not_a_silent_success(app):
    app.lgtv_connect("192.168.1.40")
    FakeLGTV.ignores = {"whiteBalanceRedGain"}
    with pytest.raises(RuntimeError, match="didn't take whiteBalanceRedGain"):
        app.lgtv_apply("wb2", [{"cid": "wb2.r_gain", "to": -6}])
    assert app.session.values["wb2.r_gain"] == 4                 # not recorded as applied


def test_each_session_backs_up_its_own_picture_mode(app):
    app.lgtv_connect("192.168.1.40")
    app.lgtv_apply("wb2", [{"cid": "wb2.r_gain", "to": -6}])
    sdr_backup = app.lgtv_backup
    FakeLGTV.tv["pictureMode"] = "hdrCinema"                      # the person switches to HDR and starts again
    app.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "hdr10_movie", "panel": "woled_tandem"})
    assert app.lgtv_backup != sdr_backup and json.loads(app.lgtv_backup.read_text())["settings"]["pictureMode"] == "hdrCinema"
    app.lgtv_apply("wb2", [{"cid": "wb2.b_gain", "to": 2}])
    with pytest.raises(RuntimeError, match="picture mode 'expert1'"):
        app.lgtv.restore(sdr_backup)                             # an old backup can't be written into this mode
    assert app.lgtv_restore()["restored"] == str(app.lgtv_backup) and FakeLGTV.tv["whiteBalanceBlueGain"] == "-3"


def test_restore_after_a_restart_puts_back_what_the_tv_had_first(app):
    from nitpick.server import App
    app.lgtv_connect("192.168.1.40")
    first = app.lgtv_backup.rename(app.lgtv_backup.with_name("lgtv-backup-20260101-000000-expert1.json"))
    app.lgtv_apply("wb2", [{"cid": "wb2.r_gain", "to": -6}])
    again = App(simulate=True)                                   # Nitpick was quit and opened again
    again.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_movie", "panel": "woled_tandem"})
    again.lgtv_connect("192.168.1.40")                           # this session's backup already holds -6
    assert json.loads(again.lgtv_backup.read_text())["settings"]["whiteBalanceRedGain"] == "-6"
    assert again.lgtv_restore()["restored"] == str(first) and FakeLGTV.tv["whiteBalanceRedGain"] == "4"


def test_a_change_that_fails_halfway_leaves_nitpick_showing_what_the_tv_has(app, monkeypatch):
    app.lgtv_connect("192.168.1.40")

    def drops(self, settings):
        self.tv["whiteBalanceRedGain"] = settings["whiteBalanceRedGain"]   # the TV took it, then the network went
        raise OSError("connection lost")
    monkeypatch.setattr(FakeLGTV, "_send", drops)
    with pytest.raises(OSError):
        app.lgtv_apply("wb2", [{"cid": "wb2.r_gain", "to": -6}])
    assert app.session.values["wb2.r_gain"] == -6


def test_the_wrong_model_year_is_refused_when_the_session_starts(app):
    app.lgtv_connect("192.168.1.40")
    for ch in ("Red", "Green", "Blue"):
        FakeLGTV.tv[f"whiteBalance{ch}"] = [0] * 22              # really a 2025 set
    with pytest.raises(lgtv.WrongYear, match="22 white balance points"):
        app.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_movie", "panel": "woled_tandem"})
    assert app.session is None and not app.session_state()["active"]


def test_a_sleeping_tv_does_not_block_a_new_session(app, monkeypatch):
    app.lgtv_connect("192.168.1.40")
    monkeypatch.setattr(FakeLGTV, "read_settings", lambda self, keys: (_ for _ in ()).throw(OSError("no route")))
    app.start_session({"tv_id": "lg_oled_2021_2026", "year": 2026, "mode": "sdr_game", "panel": "woled_tandem"})
    assert app.session.s.mode == "sdr_game"


def test_a_tv_with_the_other_point_layout_is_refused_not_written_off_by_one(app):
    FakeLGTV.tv.update({f"whiteBalance{c}": [0] * 22 for c in ("Red", "Green", "Blue")})   # a 22-point set
    with pytest.raises(RuntimeError, match="22 white balance points, but the LG 2026 profile has 24"):
        app.lgtv_connect("192.168.1.40")


def test_set_on_tv_needs_a_connection(app):
    with pytest.raises(RuntimeError, match="Not connected"):
        app.lgtv_apply("wb2", [{"cid": "wb2.r_gain", "to": 1}])


def test_bscpylgtv_still_has_the_calls_nitpick_uses():
    from bscpylgtv import WebOsClient
    for name in ("create", "connect", "disconnect", "get_picture_settings", "set_settings", "get_system_info"):
        assert callable(getattr(WebOsClient, name, None)), name
