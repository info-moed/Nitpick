from nitpick.meter import SimulatedMeter
from nitpick.patterns import SimPattern
from nitpick.tvdb import TVDatabase
from nitpick.virtualtv import VirtualTV
from nitpick.workflow import Session, Settings


def make_session(tv_id="samsung_2019", year=2019, mode="sdr_movie"):
    tv = VirtualTV()
    prof = TVDatabase().get(tv_id, year)
    s = Session(prof, Settings(tv_id, year, mode, accuracy="quick"), SimulatedMeter(tv), SimPattern(tv))
    s.acc = dict(s.acc, settle=0.0)
    return s, tv
