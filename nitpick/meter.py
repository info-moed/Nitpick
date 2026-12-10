"""Measurement back-ends.

ArgyllSession keeps one `spotread` process alive on a pseudo-terminal (the same
approach DisplayCAL uses), so continuous readings don't pay the 2–4 s
instrument start-up cost each time. ArgyllOneShot runs `spotread -O` per
reading as a fallback. SimulatedMeter drives a VirtualTV for offline testing.
"""
from __future__ import annotations

import collections
import dataclasses
import os
import re
import select
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .log import log

import numpy as np

RESULT_RE = re.compile(r"Result is XYZ:\s*([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)")
PORT_RE = re.compile(r"^\s*(\d+)\s*=\s*'([^']+)'", re.M)
# lines of the "-y" display type list in `spotread -?`, e.g. "    l    LCD, CCFL Backlight (Default)"
DISPTYPE_RE = re.compile(r"^\s{4,}([A-Za-z0-9])\s{2,}(\S.*)$")


class MeterError(RuntimeError):
    pass


@dataclass
class Reading:
    XYZ: tuple
    t: float = field(default_factory=time.time)

    @property
    def Y(self) -> float:
        return float(self.XYZ[1])


def parse_result(text: str):
    m = RESULT_RE.search(text)
    if not m:
        return None
    return tuple(float(v) for v in m.groups())


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
ARGYLL_CANDIDATES = [
    "/opt/homebrew/bin", "/usr/local/bin",
    os.path.expanduser("~/Argyll/bin"), "/Applications/Argyll/bin",
]


def find_spotread(explicit: str | None = None) -> str | None:
    if explicit and os.path.isfile(explicit):
        return explicit
    p = shutil.which("spotread")
    if p:
        return p
    for d in ARGYLL_CANDIDATES:
        c = os.path.join(d, "spotread")
        if os.path.isfile(c):
            return c
    # ~/Argyll_V3.x.x/bin
    home = os.path.expanduser("~")
    try:
        for name in sorted(os.listdir(home), reverse=True):
            if name.startswith("Argyll_V"):
                c = os.path.join(home, name, "bin", "spotread")
                if os.path.isfile(c):
                    return c
    except OSError:
        pass
    return None


def probe(spotread: str) -> dict:
    """Run `spotread -?` and extract ports and display-type selectors.

    `spotread -?` lists discovered instruments; with -Y y it also lists the
    instrument's own display calibrations (Argyll >= 3.2).
    """
    out = ""
    for args in (["-?", "-Yy"], ["-?"]):
        try:
            r = subprocess.run([spotread, *args], capture_output=True, text=True, timeout=20)
            out = (r.stdout or "") + (r.stderr or "")
            if PORT_RE.search(out):
                break
        except (OSError, subprocess.TimeoutExpired) as e:
            out = str(e)
    # Argyll also lists serial ports (e.g. Bluetooth) as possible instruments; USB meters aren't /dev paths
    ports = [{"port": int(n), "name": name, "instrument": not name.startswith("/dev/")} for n, name in PORT_RE.findall(out)]
    disptypes = []
    in_y = False
    for line in out.splitlines():
        if re.match(r"^\s*-y\s", line):
            in_y = True
            continue
        if in_y:
            if re.match(r"^\s*-[A-Za-z]", line):
                break
            m = DISPTYPE_RE.match(line)
            if m:
                disptypes.append({"key": m.group(1), "desc": m.group(2).strip()})
    version = None
    m = re.search(r"Version\s+([\d.]+)", out)
    if m:
        version = m.group(1)
    return {"ports": ports, "display_types": disptypes, "version": version, "raw": out[-4000:]}


# Where ArgyllCMS's oeminst puts imported vendor corrections (user, then all users), and DisplayCAL's data
CORRECTION_DIRS = ["~/Library/Application Support/ArgyllCMS", "/Library/Application Support/ArgyllCMS",
                   "~/Library/Application Support/DisplayCAL"]


def correction_kind(text: str) -> str | None:
    """Panel type a correction was made for, from its name/description:
    qdoled, woled_tandem, woled, lg_qned, qd_lcd or wled."""
    t = text.upper()
    if re.search(r"QD[- ]?OLED", t):  # before tandem: Samsung's 2026 QD-OLED is a "Penta Tandem"
        return "qdoled"
    if "TANDEM" in t:  # LG's 2025+ "primary RGB tandem" WOLED stack: a different spectrum from older WOLED
        return "woled_tandem"
    if "QNED" in t:  # LG QNED: the only measured one (QNED80) is a KSF-phosphor LCD, not quantum dot
        return "lg_qned"
    # X-Rite's OLED family (shipped with Calibrite PROFILER) says "created with primaries R, G, B, White": WRGB = WOLED
    if re.search(r"WOLED|WRGB|WHITE OLED|LG OLED", t) or ("OLED" in t and "WHITE" in t):
        return "woled"
    if "OLED" not in t and re.search(r"QUANTUM|QLED|\bQD\b|QD[- ]?LCD|\bPFS\b|\bKSF\b", t):
        return "qd_lcd"
    if "OLED" not in t and re.search(r"\bWLED|WHITE LED", t):  # ordinary LED-backlit LCD TVs
        return "wled"
    return None


# The panel types of Samsung and LG TVs. Picking one picks the meter correction (kind) and how the session
# treats the panel (tech: OLED anti-dimming inserts, black check, the panel-score class). tech None = keep the
# TV profile's LCD class (QLED vs mini-LED Neo QLED).
PANELS = [
    {"id": "qdoled", "brand": "Samsung", "label": "QD-OLED (S95, and S90/S85 in QD-OLED sizes)", "kind": "qdoled", "tech": "qdoled"},
    {"id": "woled", "brand": "Samsung", "label": "OLED with an LG panel (some S90/S85 sizes)", "kind": "woled", "tech": "woled"},
    {"id": "qd_lcd", "brand": "Samsung", "label": "QLED / Neo QLED (quantum-dot LCD)", "kind": "qd_lcd", "tech": None},
    {"id": "lcd", "brand": "Samsung", "label": "LED / Crystal UHD (LCD)", "kind": "wled", "tech": "lcd"},
    {"id": "woled", "brand": "LG", "label": "OLED (WOLED)", "kind": "woled", "tech": "woled"},
    {"id": "woled_tandem", "brand": "LG", "label": "Tandem OLED (G5, M5, C6H …)", "kind": "woled_tandem", "tech": "woled"},
    {"id": "lg_qned", "brand": "LG", "label": "QNED (LCD)", "kind": "lg_qned", "tech": None},
    {"id": "lcd", "brand": "LG", "label": "LED / NanoCell / UHD (LCD)", "kind": "wled", "tech": "lcd"},
]


def panel_tech(panel: str, profile_tech: str | None) -> str | None:
    p = next((x for x in PANELS if x["id"] == panel), None)
    if p is None:
        return profile_tech
    return p["tech"] or (profile_tech if (profile_tech or "").startswith("lcd") else "lcd_qd")


def comparison_corrections(panel: str, chosen: str | None, corrections: list[dict], year=None, brand=None) -> list:
    """What the meter check compares the chosen correction with: for a tandem OLED the classic-WOLED file, otherwise
    the generic X-Rite family of the same panel type, and always no correction at all. [(label, path or None)]"""
    kind = next((x["kind"] for x in PANELS if x["id"] == panel), None)
    out = []
    if kind == "woled_tandem":
        c = best_correction("woled", corrections, year, brand)
        if c and c["path"] != chosen:
            out.append((f"Classic WOLED: {c['label']}", c["path"]))
    else:
        c = next((c for c in corrections if c["kind"] == kind and c.get("family") and c["path"] != chosen), None)
        if c and chosen:
            out.append((f"Generic: {c['label']}", c["path"]))
    return out + [("No correction", None)] if chosen else out


def best_correction(panel: str, corrections: list[dict], year: int | None = None, brand: str | None = None) -> dict | None:
    """The installed correction for a panel type: exact if one was made for it, else the closest (tandem → WOLED).
    Among several: measured on a real TV before a generic X-Rite family; for LCDs the same brand first (their
    backlights differ by maker), for OLEDs the nearest model year first (one panel maker, changing by year)."""
    kind = next((x["kind"] for x in PANELS if x["id"] == panel), None)

    def rank(c):
        other_brand = bool(brand and c.get("brand") and c["brand"] != brand)
        dist = abs(c["year"] - year) if year and c.get("year") else 99
        return (c.get("family", False), other_brand if kind in ("wled", "qd_lcd", "lg_qned") else 0,
                dist, other_brand, -(c.get("year") or 0))
    for want, exact in ((kind, True), ("woled" if kind == "woled_tandem" else None, False)):
        cands = sorted((c for c in corrections if want and c["kind"] == want), key=rank)
        if cands:
            return {**cands[0], "exact": exact}
    return None


def find_corrections(dirs=CORRECTION_DIRS) -> list[dict]:
    """Meter correction files (.ccss spectral samples, .ccmx matrices) installed on this Mac."""
    out = []
    for d in dirs:
        root = Path(os.path.expanduser(d))
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if p.suffix.lower() not in (".ccss", ".ccmx"):
                continue
            try:
                head = p.read_text(encoding="utf-8", errors="replace")[:4000]
            except OSError:
                continue

            def kw(k):  # CGATS keyword line:  DISPLAY "LG OLED (WOLED)"
                m = re.search(rf'^{k}\s+"([^"]*)"', head, re.M)
                return m.group(1) if m else ""
            name = kw("DISPLAY") or kw("DESCRIPTOR") or p.stem
            tech = kw("TECHNOLOGY")
            fam = re.match(r"([A-Za-z]+?)_?Family", p.stem)  # X-Rite's EDR families, e.g. OLEDFamily_20Jul12
            family = bool(fam and kw("ORIGINATOR") == "X-Rite")
            ref = kw("REFERENCE")
            label = (f"X-Rite {fam.group(1)} family (from Calibrite PROFILER)" if family else
                     f"{name}, measured with {ref}" if ref and not family else name)
            yr = re.search(r"\((20[1-3]\d)\)", name)       # model year, written by scripts/import_corrections.py
            brand = next((b for b in ("Samsung", "LG") if name.startswith(b + " ")), None)
            out.append({"path": str(p), "name": name, "label": label, "technology": tech, "family": family,
                        "year": int(yr.group(1)) if yr else None, "brand": brand,
                        "kind": correction_kind(f"{name} {tech} {p.stem}")})
    return out


# ---------------------------------------------------------------------------
# Meters
# ---------------------------------------------------------------------------
@dataclass
class MeterConfig:
    spotread: str | None = None
    port: int = 1
    display_type: str | None = None     # -y selector (e.g. 'l', 'r', or a CCSS key from probe)
    correction: str | None = None       # path to .ccmx or .ccss  (-X)
    extra_args: list = field(default_factory=list)
    timeout_s: float = 40.0             # near-black reads on an i1D3 can take several seconds

    def args(self, oneshot: bool = False) -> list[str]:
        a = [self.spotread or "spotread", "-c", str(self.port)]
        if self.display_type:
            a += ["-y", self.display_type]
        if self.correction:
            a += ["-X", self.correction]
        if oneshot:
            a += ["-O"]
        return a + list(self.extra_args)


class Meter:
    name = "meter"

    def read(self) -> Reading:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self):
        pass


class ArgyllOneShot(Meter):
    name = "spotread -O"

    def __init__(self, cfg: MeterConfig):
        self.cfg = cfg

    def read_with_corrections(self, paths: list) -> list:
        """One reading per correction file (None = no correction): ArgyllCMS fixes it when the meter opens."""
        return [ArgyllOneShot(dataclasses.replace(self.cfg, correction=p)).read() for p in paths]

    def read(self) -> Reading:
        log.debug("spotread one-shot: %s", " ".join(self.cfg.args(oneshot=True)))
        try:
            r = subprocess.run(self.cfg.args(oneshot=True), capture_output=True, text=True, timeout=self.cfg.timeout_s)
        except subprocess.TimeoutExpired as e:
            raise MeterError("spotread timed out") from e
        xyz = parse_result(r.stdout + r.stderr)
        if xyz is None:
            raise MeterError("spotread gave no reading:\n" + (r.stdout + r.stderr)[-1500:])
        return Reading(xyz)


class ArgyllSession(Meter):
    """Persistent interactive spotread on a pty. Sends a space to trigger each reading."""
    name = "spotread (session)"

    def __init__(self, cfg: MeterConfig):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.cancel = threading.Event()   # Stop: give up waiting for a reading
        self.transcript = collections.deque(maxlen=200)  # recent raw spotread output, for Save Diagnostics
        self._start()

    def _start(self):
        import pty
        cfg = self.cfg
        self.cancel.clear()
        log.info("starting spotread: %s", " ".join(cfg.args()))
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(cfg.args(), stdin=slave, stdout=slave, stderr=slave, close_fds=True)
        os.close(slave)
        self.buf = ""
        try:
            banner = self._read_until(lambda b: "to take a reading" in b or "hit" in b.lower() and "read" in b.lower(),
                                      timeout=cfg.timeout_s)
            if self.proc.poll() is not None:
                raise MeterError("spotread exited during start-up:\n" + banner[-1500:])
        except BaseException:
            self.close()  # a spotread left running keeps the meter, so the one-shot fallback couldn't open it
            raise

    def _read_until(self, pred, timeout: float) -> str:
        end = time.time() + timeout
        while time.time() < end and not self.cancel.is_set():
            if pred(self.buf):
                out, self.buf = self.buf, ""
                self.transcript.append(out)
                log.debug("spotread: %s", out.strip()[-400:])
                return out
            r, _, _ = select.select([self.master], [], [], 0.1)
            if r:
                try:
                    chunk = os.read(self.master, 4096).decode("utf-8", "replace")
                except OSError:
                    break
                self.buf += chunk
            elif self.proc.poll() is not None:
                break
        out, self.buf = self.buf, ""
        self.transcript.append(out)
        if pred(out):
            return out
        if self.cancel.is_set():
            raise MeterError("Stopped while waiting for the meter")
        if self.proc.poll() is not None:
            log.warning("spotread exited; output: %s", out.strip()[-400:])
            raise MeterError("The meter stopped answering (spotread quit). Check its USB cable, then run the step "
                             "again. spotread said:\n" + out[-1500:])
        log.warning("spotread didn't give the expected answer in time; output: %s", out.strip()[-400:])
        raise MeterError("Timed out waiting for spotread. Output so far:\n" + out[-1500:])

    def read(self) -> Reading:
        with self.lock:
            if self.proc.poll() is not None:
                self.close()
                self._start()   # e.g. the cable was replugged after the meter dropped out
            self.cancel.clear()
            os.write(self.master, b" ")
            try:
                out = self._read_until(lambda b: RESULT_RE.search(b) is not None or "failed" in b.lower(),
                                       timeout=self.cfg.timeout_s)
            except MeterError:
                if self.proc.poll() is None:   # its answer may still come and be taken for the next patch
                    self.close()
                    self._start()
                raise
            xyz = parse_result(out)
            if xyz is None:
                raise MeterError("Measurement failed:\n" + out[-1500:])
            return Reading(xyz)

    def read_with_corrections(self, paths: list) -> list:
        """Readings with other correction files (None = none), for the meter check's A/B. The meter can only be
        open once, so this session's spotread is closed for the one-shot reads and then started again."""
        with self.lock:
            self.close()
            try:
                return ArgyllOneShot(self.cfg).read_with_corrections(paths)
            finally:
                self._start()

    def close(self):
        try:
            if self.proc.poll() is None:
                os.write(self.master, b"q")
                time.sleep(0.3)
                if self.proc.poll() is None:
                    os.write(self.master, b"\x1b")
                    self.proc.wait(timeout=3)
        except Exception:
            pass
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=3)  # reap it: the meter is only free once the process is gone
            try:
                os.close(self.master)
            except OSError:
                pass


class SimulatedMeter(Meter):
    """Reads whatever the VirtualTV is currently showing, with optional noise."""
    name = "simulator"

    def __init__(self, tv, noise: float = 0.002, seed: int = 1):
        self.tv = tv
        self.noise = noise
        self.rng = np.random.default_rng(seed)

    def read(self) -> Reading:
        XYZ = np.asarray(self.tv.current_XYZ(), dtype=float)
        if self.noise:
            XYZ = XYZ * (1 + self.rng.normal(0, self.noise, 3)) + np.abs(self.rng.normal(0, 0.0005, 3))
        return Reading(tuple(float(v) for v in XYZ))


def open_meter(cfg: MeterConfig, persistent: bool = True) -> Meter:
    cfg.spotread = find_spotread(cfg.spotread)
    if not cfg.spotread:
        raise MeterError("ArgyllCMS spotread not found. Install with `brew install argyll-cms` (see README).")
    if persistent:
        try:
            return ArgyllSession(cfg)
        except Exception:
            pass
    return ArgyllOneShot(cfg)

