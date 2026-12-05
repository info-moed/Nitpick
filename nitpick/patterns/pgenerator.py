"""PGenerator / PGenerator+ (Raspberry Pi 4) network pattern source: SDR, HDR10, HLG, Dolby Vision.

This is how a Mac calibrates Dolby Vision: the Mac runs Nitpick and the meter, the Pi is the
HDMI source and emits real Dolby Vision (low-latency DV with RPU), HDR10 or HLG signalling.

Protocol (TCP port 85, every command terminated by 0x02 0x0D) as implemented by the GPL-3.0
`pgen_client` by quietvoid: https://github.com/quietvoid/pgen_client
"""
from __future__ import annotations

import re
import socket
import threading

from . import PatternOutput

END = b"\x02\x0d"

# enum values from pgen_client/src/pgen/mod.rs
COLOR_FORMAT = {"rgb": 0, "ycc444": 1, "ycc422": 2}
QUANT = {"limited": 1, "full": 2}
COLORIMETRY = {"default": 0, "bt709ycc": 2, "bt2020rgb": 9}
EOTF = {"sdr": 0, "hdr_gamma": 1, "pq": 2, "hlg": 3}
PRIMARIES = {"rec709": 0, "rec2020": 1, "p3d65": 2, "dcip3": 3}
DV_MAP = {"absolute": 1, "relative": 2}


class PGenerator(PatternOutput):
    name = "PGenerator (Raspberry Pi)"

    def __init__(self, host: str, port: int = 85, width: int | None = None, height: int | None = None):
        self.host, self.port = host, port
        self.sock = None
        self.lock = threading.Lock()
        self.width, self.height = width, height
        self.mode = None
        self.bits = 8
        self.limited = False
        self.current = None
        self.connect()

    # -- transport ----------------------------------------------------------
    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=10)
        if self.cmd("IS_ALIVE") != "ALIVE":
            raise ConnectionError(f"{self.host}:{self.port} is not answering as PGenerator")
        if not self.width:
            m = re.search(r"(\d{3,4})x(\d{3,4})", self.cmd("CMD:GET_MODE") or "")
            self.width, self.height = (int(m.group(1)), int(m.group(2))) if m else (1920, 1080)

    def cmd(self, text: str) -> str:
        with self.lock:
            self.sock.sendall(text.encode() + END)
            buf = b""
            while not buf.endswith(END):
                chunk = self.sock.recv(8192)
                if not chunk:
                    break
                buf += chunk
            return buf[:-2].decode("utf-8", "replace") if buf.endswith(END) else buf.decode("utf-8", "replace")

    def set_conf(self, key: str, value: int) -> bool:
        return self.cmd(f"CMD:SET_PGENERATOR_CONF_{key}:{value}") == "OK:"

    # -- output mode ---------------------------------------------------------
    def configure(self, mode: str, max_mdl: int = 1000, min_mdl: int = 1, maxcll: int = 1000, maxfall: int = 400,
                  primaries: str = "p3d65"):
        """mode: 'sdr' | 'hdr10' | 'hlg' | 'dovi'. Restarts the generator so the HDMI infoframes change."""
        is_sdr, is_hdr, is_dv = mode == "sdr", mode in ("hdr10", "hlg"), mode == "dovi"
        for k, v in (("IS_SDR", is_sdr), ("IS_HDR", is_hdr or is_dv), ("IS_LL_DOVI", is_dv), ("IS_STD_DOVI", is_dv),
                     ("DV_STATUS", is_dv), ("DV_INTERFACE", is_dv)):
            self.set_conf(k, int(v))
        if is_sdr:
            self.set_conf("COLORIMETRY", COLORIMETRY["bt709ycc"])
            self.bits = 8
        elif is_hdr:
            self.set_conf("COLORIMETRY", COLORIMETRY["bt2020rgb"])
            self.set_conf("MAX_BPC", 10)
            self.set_conf("EOTF", EOTF["hlg" if mode == "hlg" else "pq"])
            self.set_conf("PRIMARIES", PRIMARIES[primaries])
            for k, v in (("MAX_LUMA", max_mdl), ("MIN_LUMA", min_mdl), ("MAX_CLL", maxcll), ("MAX_FALL", maxfall)):
                self.set_conf(k, v)
            self.bits = 10
        else:  # Dolby Vision: RGB full 8-bit tunnel, absolute mapping (pgen_client defaults)
            self.set_conf("COLOR_FORMAT", COLOR_FORMAT["rgb"])
            self.set_conf("RGB_QUANT_RANGE", QUANT["full"])
            self.set_conf("MAX_BPC", 8)
            self.set_conf("COLORIMETRY", COLORIMETRY["bt709ycc"])
            self.set_conf("DV_MAP_MODE", DV_MAP["absolute"])
            self.set_conf("PRIMARIES", PRIMARIES["rec2020"])
            self.bits = 8
        self.limited = False
        self.cmd("RESTARTPGENERATOR:")
        self.mode = mode
        try:
            self.sock.close()
        except OSError:
            pass
        import time
        time.sleep(4)
        self.connect()

    # -- patches ---------------------------------------------------------------
    def _code(self, v: float) -> int:
        n = (1 << self.bits) - 1
        if self.limited:
            s = 1 << (self.bits - 8)
            return int(round(16 * s + v * 219 * s))
        return int(round(min(max(v, 0.0), 1.0) * n))

    def show(self, rgb, window_pct=18, background=0.0, hdr=False, label="", patch=None, pos=(0.5, 0.5)):
        W, H = self.width, self.height
        if window_pct >= 100:
            w, h = W, H
        else:
            a = (window_pct / 100.0) ** 0.5
            w, h = int(W * a), int(H * a)
        x = int(min(max(pos[0] * W - w / 2, 0), W - w))
        y = int(min(max(pos[1] * H - h / 2, 0), H - h))
        r, g, b = (self._code(v) for v in rgb)
        bg = self._code(background)
        rect = "RECTANGLE" if self.bits == 8 else "RECTANGLE10bit"
        self.cmd(f"RGB={rect};{w},{h};0;{r},{g},{b};{bg},{bg},{bg};0,0,{x},{y};-1")
        self.current = {"rgb": list(rgb), "codes": [r, g, b], "window": window_pct, "label": label,
                        "mode": self.mode, "pos": list(pos)}

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
