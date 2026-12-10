"""A real pty spotread session against a fake spotread that answers late, quits or hangs."""
import os
import threading
import time

import pytest

from nitpick.meter import ArgyllSession, MeterConfig, MeterError

SP = os.path.join(os.path.dirname(__file__), "fake", "spotread_faulty")


@pytest.fixture
def meter(monkeypatch):
    made = []

    def make(mode, at=2, timeout=1.0):
        monkeypatch.setenv("FAKE_MODE", mode)
        monkeypatch.setenv("FAKE_AT", str(at))
        made.append(ArgyllSession(MeterConfig(spotread=SP, timeout_s=timeout)))
        return made[-1]
    yield make
    for m in made:
        m.close()


def test_a_late_answer_is_never_taken_for_the_next_patch(meter, monkeypatch):
    m = meter("late")
    assert m.read().XYZ[1] == 101
    with pytest.raises(MeterError, match="Timed out"):
        m.read()                                   # reading 2 answers after the timeout …
    monkeypatch.setenv("FAKE_MODE", "ok")
    time.sleep(2.5)                                # … by now its late answer would be waiting
    assert m.read().XYZ[1] == 101                  # a fresh spotread's first reading, not the stale 102


def test_a_meter_that_drops_out_says_so_and_recovers_when_back(meter, monkeypatch):
    m = meter("die")
    m.read()
    with pytest.raises(MeterError, match="stopped answering"):
        m.read()
    monkeypatch.setenv("FAKE_MODE", "ok")          # plugged back in
    assert m.read().XYZ[1] == 101


def test_stop_ends_a_reading_that_hangs(meter):
    m = meter("hang", timeout=40)
    m.read()
    threading.Timer(0.5, m.cancel.set).start()
    t = time.time()
    with pytest.raises(MeterError, match="Stopped"):
        m.read()
    assert time.time() - t < 6                     # not the 40 s timeout
