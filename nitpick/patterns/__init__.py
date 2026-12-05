"""Pattern outputs. Each implements show(signal_rgb, window_pct, background, hdr=False, label='', patch=None)."""
from __future__ import annotations

import threading


class PatternOutput:
    name = "base"

    def show(self, rgb, window_pct=18, background=0.0, hdr=False, label="", patch=None, pos=(0.5, 0.5)):  # pragma: no cover
        raise NotImplementedError

    def close(self):
        pass


class SimPattern(PatternOutput):
    """Drives a VirtualTV (tests / demo mode)."""
    name = "simulator"

    def __init__(self, tv):
        self.tv = tv
        self.current = None

    def show(self, rgb, window_pct=18, background=0.0, hdr=False, label="", patch=None, pos=(0.5, 0.5)):
        self.current = {"rgb": rgb, "window": window_pct, "label": label, "pos": pos}
        self.tv.show(patch.rgb if patch is not None else rgb, window_pct, pos)


class StatePattern(PatternOutput):
    """Publishes the current patch for a browser pattern window or an external/USB source prompt.

    `wait_for_user=True` blocks show() until the UI confirms the patch is on screen
    (used for USB pattern files and external generators: Dolby Vision, HDR10+, HLG).
    """
    name = "external"

    def __init__(self, wait_for_user: bool = False):
        self.wait_for_user = wait_for_user
        self.current = None
        self.seq = 0
        self._ack = threading.Event()

    def show(self, rgb, window_pct=18, background=0.0, hdr=False, label="", patch=None, pos=(0.5, 0.5)):
        self.seq += 1
        code8 = [round(v * 255) for v in rgb]
        code10 = [round(v * 1023) for v in rgb]
        self.current = {"seq": self.seq, "rgb": list(rgb), "window": window_pct, "background": background,
                        "hdr": hdr, "label": label, "code8": code8, "code10": code10,
                        "pid": getattr(patch, "pid", None), "awaiting": self.wait_for_user, "pos": list(pos)}
        if self.wait_for_user and patch is not None:
            self._ack.clear()
            self._ack.wait()
            self.current["awaiting"] = False

    def acknowledge(self):
        self._ack.set()
