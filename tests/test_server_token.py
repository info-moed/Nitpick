"""The local server must refuse requests without the launch secret (other web pages can't drive it)."""
import json
import urllib.error
import urllib.request

import pytest

from nitpick.server import App, serve


def test_token_required_and_cookie_works():
    app = App(simulate=True)
    httpd = serve(app, 0, open_browser=False, token="s3cret")
    base = f"http://127.0.0.1:{app.port}"
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/state", timeout=5)
        assert e.value.code == 403
        req = urllib.request.Request(base + "/api/session", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        assert e.value.code == 403
        r = urllib.request.urlopen(base + "/?t=s3cret", timeout=5)
        cookie = r.headers["Set-Cookie"].split(";")[0]
        assert "SameSite=Strict" in r.headers["Set-Cookie"]
        r = urllib.request.urlopen(urllib.request.Request(base + "/api/state", headers={"Cookie": cookie}), timeout=5)
        assert json.loads(r.read()) == {"active": False}
    finally:
        httpd.shutdown()


def test_no_tv_screen_refuses_to_start():
    """Without a TV screen nothing is drawn; measuring anyway would calibrate against whatever the TV shows."""
    app = App(simulate=False)  # no pattern window available, as when the TV is mirrored or unplugged
    with pytest.raises(ValueError, match="No TV screen found"):
        app.start_session({"tv_id": "lg_oled_2021_2026", "mode": "sdr_movie"})
    assert app.meter is None   # refused before opening the meter


def test_shared_logs_never_carry_the_launch_secret():
    from nitpick.log import scrub
    out = scrub("GET /api/state?x=1&t=Ab3_x-9 and http://127.0.0.1:8765/?t=SECRETTOKEN123")
    assert "Ab3_x-9" not in out and "SECRETTOKEN123" not in out and "x=1" in out
