import socket
import threading

import pytest

from nitpick.patterns.pgenerator import PGenerator
from nitpick.patternfiles import rgb_to_ycbcr_limited, canonical_patches
from nitpick.meter import parse_result, RESULT_RE


class FakePGen(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        self.log = []

    def run(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        buf = b""
        while True:
            d = c.recv(4096)
            if not d:
                return
            buf += d
            while b"\x02\x0d" in buf:
                cmd, buf = buf.split(b"\x02\x0d", 1)
                cmd = cmd.decode()
                self.log.append(cmd)
                if cmd == "IS_ALIVE":
                    rep = "ALIVE"
                elif cmd == "CMD:GET_MODE":
                    rep = "GET_MODE:3840x2160@60"
                elif cmd.startswith("CMD:SET"):
                    rep = "OK:"
                else:
                    rep = "OK"
                c.sendall(rep.encode() + b"\x02\x0d")


def test_pgenerator_protocol(monkeypatch):
    srv = FakePGen()
    srv.start()
    import time
    monkeypatch.setattr(time, "sleep", lambda s: None)
    pg = PGenerator("127.0.0.1", srv.port)
    assert (pg.width, pg.height) == (3840, 2160)
    pg.configure("dovi")
    assert "CMD:SET_PGENERATOR_CONF_IS_LL_DOVI:1" in srv.log
    assert "CMD:SET_PGENERATOR_CONF_DV_MAP_MODE:1" in srv.log
    pg.show((0.5, 0.5, 0.5), 10)
    last = [l for l in srv.log if l.startswith("RGB=")][-1]
    assert last.startswith("RGB=RECTANGLE;1214,683;0;128,128,128;0,0,0;0,0,")
    pg.configure("hdr10")
    pg.show((1.0, 0, 0), 100)
    assert [l for l in srv.log if l.startswith("RGB=")][-1].startswith("RGB=RECTANGLE10bit;3840,2160;0;1023,0,0")


def test_ycbcr_reference_values():
    assert rgb_to_ycbcr_limited((1, 1, 1), "bt2020", 10) == (940, 512, 512)
    assert rgb_to_ycbcr_limited((0, 0, 0), "bt709", 8) == (16, 128, 128)
    assert rgb_to_ycbcr_limited((1, 0, 0), "bt709", 8) == (63, 102, 240)


def test_spotread_parse():
    out = "Place instrument...\n Result is XYZ: 95.123456 100.000000 108.900000, D50 Lab: 100.0 0.0 0.0\n"
    assert parse_result(out) == (95.123456, 100.0, 108.9)


def test_usb_snap():
    from tests_helpers import make_session
    s, tv = make_session()
    s.set_file_patterns(canonical_patches("sdr"))
    from nitpick.targets import gray
    m = s.measure(gray(0.333))
    assert m.pid in s.file_patches


def test_spotread_pty_session():
    import os
    from nitpick.meter import ArgyllSession, MeterConfig
    exe = os.path.join(os.path.dirname(__file__), "fake", "spotread")
    m = ArgyllSession(MeterConfig(spotread=exe, timeout_s=10))
    r1, r2 = m.read(), m.read()
    m.close()
    assert r1.XYZ == (96.0, 101.0, 109.0) and r2.XYZ == (97.0, 102.0, 110.0)


def test_spotread_that_never_gets_ready_is_stopped(tmp_path):
    """A start-up timeout must not leave spotread running: it would keep the meter from the one-shot fallback."""
    import os
    import stat

    import pytest

    from nitpick.meter import ArgyllSession, MeterConfig, MeterError
    pidfile = tmp_path / "pid"
    exe = tmp_path / "spotread"
    exe.write_text(f"#!/bin/sh\necho $$ > {pidfile}\nexec sleep 30\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    with pytest.raises(MeterError):
        ArgyllSession(MeterConfig(spotread=str(exe), timeout_s=0.5))
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)


def test_ab_reads_close_the_session_read_once_per_correction_and_reopen(tmp_path):
    """The meter can only be open once: the A/B one-shot reads must close the live spotread and start it again."""
    import stat

    from nitpick.meter import ArgyllSession, MeterConfig
    exe = tmp_path / "spotread"
    exe.write_text('''#!/usr/bin/env python3
import os, sys, termios, tty
args = sys.argv[1:]
corr = args[args.index("-X") + 1] if "-X" in args else None
z = {None: 108.0, "/a.ccss": 111.0}.get(corr, 99.0)
if "-O" in args:
    print(f"Result is XYZ: 95.000000 100.000000 {z:.6f}, D50 Lab: 100 0 0", flush=True); sys.exit(0)
fd = sys.stdin.fileno(); tty.setcbreak(fd)
print("Place instrument on spot to be measured,")
print("Hit ESC or Ctrl-c to exit, any other key to take a reading:", flush=True)
while True:
    c = os.read(fd, 1)
    if c in (b"q", b"\\x1b", b""): break
    print(f"\\n Result is XYZ: 95.000000 100.000000 {z:.6f}, D50 Lab: 100 0 0", flush=True)
    print("Hit ESC or Ctrl-c to exit, any other key to take a reading:", flush=True)
''')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    m = ArgyllSession(MeterConfig(spotread=str(exe), correction="/tandem.ccss", timeout_s=10))
    try:
        first_pid = m.proc.pid
        assert m.read().XYZ[2] == 99.0                        # opened with the applied correction
        a, none = m.read_with_corrections(["/a.ccss", None])
        assert (a.XYZ[2], none.XYZ[2]) == (111.0, 108.0)      # one reading per correction, none = no -X
        assert m.proc.pid != first_pid and m.proc.poll() is None
        assert m.read().XYZ[2] == 99.0                        # reopened with the applied correction again
    finally:
        m.close()
