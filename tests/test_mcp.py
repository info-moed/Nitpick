"""MCP bridge end to end: a real `python -m nitpick --mcp` process, MCP over stdio, against the app's server
running the virtual TV. Calibrates the 2-point white balance through the tools only."""
import json
import subprocess
import sys

import pytest

from nitpick.mcp import handle, write_connection
from nitpick.server import App, serve


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))  # connection file and sessions go here, not in the real profile
    return tmp_path


class Client:
    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, "-m", "nitpick", "--mcp"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, env=env)
        self.n = 0

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        if notify:
            return None
        out = json.loads(self.p.stdout.readline())
        assert out["id"] == self.n
        return out

    def tool(self, name, **args):
        res = self.send("tools/call", {"name": name, "arguments": args})["result"]
        assert not res["isError"], res["content"][0]["text"]
        return json.loads(res["content"][0]["text"])

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)


def test_calibrate_white_balance_over_mcp(home):
    import os
    app = App(simulate=True)
    httpd = serve(app, 0, open_browser=False, token="tok")
    write_connection(app.port, "tok")
    assert (home / "Library/Application Support/Nitpick/connection.json").stat().st_mode & 0o077 == 0  # only you
    c = Client({**os.environ, "HOME": str(home)})
    try:
        init = c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "1"}})["result"]
        assert init["serverInfo"]["name"] == "nitpick" and "tools" in init["capabilities"]
        c.send("notifications/initialized", notify=True)
        names = {t["name"] for t in c.send("tools/list")["result"]["tools"]}
        assert {"nitpick_start_session", "nitpick_run_step", "nitpick_apply_suggestion"} <= names

        info = c.tool("nitpick_info")
        assert info["simulate"] and any(t["id"] == "samsung_2019" for t in info["tvs"])
        st = c.tool("nitpick_start_session", tv_id="samsung_2019", mode="sdr_movie", year=2019, accuracy="quick")
        assert st["setup_checklist"]["items"]

        assert c.tool("nitpick_run_step", step="metercheck")["result"]["passed"]
        assert c.tool("nitpick_run_step", step="baseline")["state"] == "done"
        first = c.tool("nitpick_run_step", step="wb2")["result"]
        assert not first["passed"] and first["moves"]
        for _ in range(6):
            applied = c.tool("nitpick_apply_suggestion", step="wb2")
            assert applied["applied"]
            res = c.tool("nitpick_run_step", step="wb2")["result"]
            assert "retest" in res  # predicted vs actual recorded, as in the window
            if res["passed"]:
                break
        assert res["passed"] and res["metric"] < first["metric"]

        status = c.tool("nitpick_status")
        assert status["results"]["wb2"]["passed"] and status["job"]["state"] == "done"
        assert c.tool("nitpick_save_report")["saved"].endswith(".html")

        bad = c.send("tools/call", {"name": "nitpick_run_step", "arguments": {"step": "nope"}})["result"]
        assert bad["isError"]
        assert c.send("no/such/method")["error"]["code"] == -32601
    finally:
        c.close()
        httpd.shutdown()


def test_app_not_open_is_a_clear_tool_error(home):
    out = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "nitpick_status", "arguments": {}}})
    assert out["result"]["isError"] and "Nitpick isn't open" in out["result"]["content"][0]["text"]
