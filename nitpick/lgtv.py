"""LG webOS network control: read and set the picture settings Nitpick adjusts, instead of pressing the remote.

Talks to the TV through bscpylgtv (MIT, github.com/chros73/bscpylgtv), the library calibration tools use for LG
TVs. The first connection shows a pairing prompt on the TV; the key is kept in
~/Library/Application Support/Nitpick/lgtv.sqlite. Changes apply to the TV's current picture mode and input.
The values found when connecting are saved first, so Restore can put them back.

Setting names and the multipoint positions per year come from LG's own picture-settings data as documented in
bscpylgtv (docs/available_settings_*.md): 22 points (2.5 … 100 IRE) on 2020, 2021 and 2023–2025, 24 points
(1, 2, 3, 5 … 100 IRE) on 2022 and 2026. Single values are sent as strings, multipoint values as integer arrays,
the way bscpylgtv's own presets do.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from .log import log

P22 = [2.5, 5, 7.5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100]
P24 = [1, 2, 3, 5, 7.5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100]
CHANNEL = {"r": "Red", "g": "Green", "b": "Blue"}
CMS_KEY = {"lum": "Luminance", "sat": "Saturation", "hue": "Hue"}   # LG's menu calls Hue "Tint"
SCALAR = {"backlight": "backlight", "black_level": "brightness", "contrast": "contrast",
          **{f"wb2.{c}_{k}": f"whiteBalance{CHANNEL[c]}{k.title()}" for c in "rgb" for k in ("gain", "offset")}}


def points(year: int | None) -> list:
    return P24 if year in (2022, 2026) else P22


def setting_for(cid: str, year: int | None):
    """Nitpick control id → (LG setting name, index in its multipoint array or None). None if not settable."""
    if cid in SCALAR:
        return SCALAR[cid], None
    if cid.startswith("cms."):
        _, color, ch = cid.split(".")
        return (f"colorManagement{CMS_KEY[ch]}{color.title()}", None) if ch in CMS_KEY else None
    if cid.startswith("wbmp."):
        pt, ch = cid[len("wbmp."):].rsplit(".", 1)   # wbmp.2.5.r → "2.5", "r"
        pts = points(year)
        if ch in CHANNEL and float(pt) in pts:
            return f"whiteBalance{CHANNEL[ch]}", pts.index(float(pt))
    return None


def keys_for(cids, year) -> list:
    return sorted({s[0] for c in cids if (s := setting_for(c, year))})


def values_from(settings: dict, cids, year) -> dict:
    """LG picture settings → Nitpick control values."""
    out = {}
    for cid in cids:
        s = setting_for(cid, year)
        if not s or s[0] not in settings:
            continue
        v = settings[s[0]]
        try:
            out[cid] = int(float(v[s[1]] if s[1] is not None else v))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def settings_from(values: dict, current: dict, year) -> dict:
    """Nitpick control values → the LG settings to send. Multipoint arrays start from the TV's current ones."""
    out = {}
    for cid, v in values.items():
        s = setting_for(cid, year)
        if not s:
            continue
        name, idx = s
        if idx is None:
            out[name] = str(int(v))
        else:
            arr = out.get(name) or [int(x) for x in current.get(name, [0] * len(points(year)))]
            arr[idx] = int(v)
            out[name] = arr
    if any(k.startswith("whiteBalance") and isinstance(v, list) for k, v in out.items()):
        out["whiteBalanceMethod"] = str(len(points(year)))   # show the multipoint menu, as you would by hand
    elif any(k.endswith(("Gain", "Offset")) and k.startswith("whiteBalance") for k in out):
        out["whiteBalanceMethod"] = "2"
    return out


# The TV picture mode each Nitpick mode calibrates: a mode already in the set is kept (Expert or Filmmaker are both
# fine for movies); otherwise the first one is chosen. HDR modes only exist while the TV receives an HDR signal.
PICTURE_MODES = {"sdr_movie": ("filmMaker", "expert1", "expert2"), "sdr_game": ("game",),
                 "hdr10_movie": ("hdrFilmMaker", "hdrCinema"), "hdr10_game": ("hdrGame",)}


class NotPaired(RuntimeError):
    """The TV no longer accepts Nitpick's pairing (it was reset, or forgot it): it must be allowed again."""


class FirmwareBlocked(NotPaired):
    """Paired, but the firmware keeps picture settings from apps like Nitpick (LG webOS 26)."""


class WrongYear(RuntimeError):
    """The TV's multipoint point count doesn't match the chosen model year."""


class LGTV:
    """One LG TV. Each call opens a connection, does its work and closes it (a second or so)."""

    def __init__(self, host: str, year: int | None, key_file: Path, timeout: float = 60):
        self.host, self.year, self.key_file, self.timeout = host, year, Path(key_file), timeout
        self.model = None

    async def _with_client(self, work):
        from bscpylgtv import WebOsClient   # only needed for LG network control
        self.key_file.parent.mkdir(parents=True, exist_ok=True)
        client = await WebOsClient.create(self.host, key_file_path=str(self.key_file), states=[], ping_interval=None)
        await asyncio.wait_for(client.connect(), self.timeout)   # first time: waits for "Allow" on the TV
        try:
            return await work(client)
        finally:
            await client.disconnect()

    def _run(self, work):
        try:
            return asyncio.run(self._with_client(work))
        except Exception as e:  # noqa: BLE001
            if "401" in str(e) or "not registered" in str(e).lower():   # the TV answers, but not to this pairing
                raise NotPaired("The TV no longer accepts Nitpick's connection (it forgot the pairing). Connect "
                                "again in the equipment step and choose Allow on the TV.") from e
            raise

    async def _pair(self):
        """Pair; when the TV rejects the library's signed identity (LG blacklisted that shared certificate in 2026
        firmware), pair again without it: the TV then shows its usual Allow prompt."""
        try:
            await self._pair_once(signed=True)
        except RuntimeError as e:
            if "blacklisted certificate" not in str(e):
                raise
            log.warning("LG %s: the TV rejects the signed pairing identity; pairing without it", self.host)
            await self._pair_once(signed=False)

    async def _pair_once(self, signed: bool):
        """Ask the TV to pair (it shows Allow), logging every answer: bscpylgtv only says "Unable to pair", which
        doesn't tell a refused request from a PIN request or a TV that wasn't asked at all."""
        import ssl
        import websockets
        from bscpylgtv import WebOsClient
        msg = WebOsClient(self.host, states=[], ping_interval=None).registration_msg()   # the library's own request
        if not signed:
            msg["payload"]["manifest"] = {k: v for k, v in msg["payload"]["manifest"].items()
                                          if k not in ("signed", "signatures")}
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # the TV's certificate is its own
        log.info("LG %s: asking the TV to pair – choose Allow on the TV", self.host)
        async with websockets.connect(f"wss://{self.host}:3001", ssl=ctx, ping_interval=None, max_size=None,
                                      open_timeout=10) as ws:
            await ws.send(json.dumps(msg))
            end = time.monotonic() + self.timeout
            while time.monotonic() < end:
                r = json.loads(await asyncio.wait_for(ws.recv(), end - time.monotonic()))
                shown = {**r, "payload": {k: ("…" if k == "client-key" else v) for k, v in (r.get("payload") or {}).items()}}
                log.info("LG %s pairing: the TV answered %s", self.host, json.dumps(shown)[:600])
                if r.get("type") == "registered":
                    from sqlitedict import SqliteDict
                    with SqliteDict(str(self.key_file), autocommit=True) as keys:
                        keys[self.host] = r["payload"]["client-key"]
                    return
                if r.get("type") == "error":
                    if "blacklisted certificate" in str(r.get("error")):
                        raise RuntimeError(f"The TV refused to pair: {r.get('error')}")
                    raise RuntimeError(f"The TV refused to pair: {r.get('error')}. On the TV, check Settings › General › "
                                       "External Devices › 'TV On With Mobile' / 'LG Connect Apps' is on, then try again.")
                kind = (r.get("payload") or {}).get("pairingType")
                if r.get("type") == "response" and kind and kind not in ("PROMPT", "COMBINED"):
                    raise RuntimeError(f"The TV asks for a PIN ({kind}) instead of Allow, which Nitpick can't enter yet.")
        raise RuntimeError("Nobody chose Allow on the TV in time. Connect again and choose Allow on the TV.")

    def _forget_pairing(self):
        from sqlitedict import SqliteDict   # where bscpylgtv keeps the key, per TV address
        with SqliteDict(str(self.key_file), autocommit=True) as keys:
            keys.pop(self.host, None)

    def connect(self) -> dict:
        """Connect and check the TV really lets Nitpick at its settings. A TV that forgot the pairing still says
        hello, then refuses every setting: then the old key is dropped and the TV asks to Allow again."""
        async def work(c):
            info = await c.get_system_info()
            return info or {}
        from sqlitedict import SqliteDict
        self.key_file.parent.mkdir(parents=True, exist_ok=True)
        with SqliteDict(str(self.key_file)) as keys:
            fresh = self.host not in keys
        if fresh:   # first time, or a pairing the TV forgot: pair with the TV's answers in the log
            asyncio.run(self._pair())
        info = self._run(work)
        try:
            self.read_settings(["pictureMode"])
        except NotPaired as e:
            if not fresh:   # an old pairing the TV no longer knows: drop it, ask for Allow again (once)
                log.warning("LG %s: the TV forgot the pairing; asking it to allow Nitpick again", self.host)
                self._forget_pairing()
                asyncio.run(self._pair())
                info = self._run(work)
            try:
                self.read_settings(["pictureMode"])
            except NotPaired:
                raise FirmwareBlocked("The TV is paired, but its firmware no longer lets apps like Nitpick read or change "
                                "picture settings (LG blocked the identity they used). Nitpick shows every change "
                                "for the remote instead.") from e
        self.model = info.get("modelName") or "LG TV"
        log.info("LG TV at %s connected: %s", self.host, self.model)
        return {"model": self.model}

    def read_settings(self, keys) -> dict:
        async def work(c):
            return await c.get_picture_settings(keys=list(keys))
        return self._run(work) or {}

    def _send(self, settings: dict):
        self._run(lambda c: c.set_settings(category="picture", settings=settings))

    def write_settings(self, settings: dict):
        """Send, then read back: LG's interface never says whether a setting was taken."""
        log.info("LG %s: setting %s", self.host, json.dumps(settings)[:2000])
        if not settings:
            return
        self._send(settings)
        for wait in (0, 1, 2):   # the TV may take a moment to apply
            time.sleep(wait)
            got = self.read_settings(list(settings))
            missed = sorted(k for k, v in settings.items() if _norm(got.get(k)) != _norm(v))
            if not missed:
                return
        raise RuntimeError(f"The TV didn't take {', '.join(missed)} (it shows {[got.get(k) for k in missed]}). "
                           "Set them with the remote, or check that the TV is in the picture mode you are calibrating.")

    def ensure_picture_mode(self, mode: str) -> str | None:
        """Switch the TV to the picture mode this Nitpick mode calibrates (if it isn't in one already). Returns the
        picture mode the TV shows now, None when this mode has no LG picture mode to choose."""
        want = PICTURE_MODES.get(mode)
        now = self.read_settings(["pictureMode"]).get("pictureMode")
        if not want or now in want:
            return now
        log.info("LG %s: switching picture mode %s → %s", self.host, now, want[0])
        self._send({"pictureMode": want[0]})
        for wait in (1, 2, 3):   # the TV takes a moment to change picture mode
            time.sleep(wait)
            now = self.read_settings(["pictureMode"]).get("pictureMode")
            if now == want[0]:
                return now
        raise RuntimeError(f"The TV stayed in picture mode {now!r} instead of {want[0]!r}.")

    def settable(self, cid) -> bool:
        """Whether Nitpick can set this control over the network (Gamma, for one, is a named choice: by hand)."""
        return setting_for(cid, self.year) is not None

    # -- Nitpick values ------------------------------------------------------
    def _same_points(self, settings: dict) -> dict:
        """A multipoint array of the wrong length means the wrong model year: every point would be off by one."""
        want = len(points(self.year))
        for k, v in settings.items():
            if isinstance(v, list) and len(v) != want:
                raise WrongYear(f"This TV has {len(v)} white balance points, but the LG {self.year} profile has "
                                   f"{want}. Choose the model year that matches: 2022 and 2026 sets have 24 points, "
                                   "2020, 2021 and 2023–2025 sets have 22.")
        return settings

    def read(self, cids) -> dict:
        return values_from(self._same_points(self.read_settings(keys_for(cids, self.year))), cids, self.year)

    def write(self, values: dict):
        arrays = {s[0] for c in values if (s := setting_for(c, self.year)) and s[1] is not None}
        current = self._same_points(self.read_settings(sorted(arrays))) if arrays else {}
        self.write_settings(settings_from(values, current, self.year))

    def backup(self, cids, folder: Path) -> Path:
        """Save the TV's current values of everything Nitpick may change (plus the white balance method)."""
        keys = keys_for(cids, self.year) + ["whiteBalanceMethod", "pictureMode"]
        data = {"host": self.host, "model": self.model, "year": self.year, "t": time.time(),
                "settings": self.read_settings(keys)}
        mode = "".join(ch for ch in str(data["settings"].get("pictureMode", "")) if ch.isalnum())
        p = Path(folder) / (time.strftime("lgtv-backup-%Y%m%d-%H%M%S") + (f"-{mode}" if mode else "") + ".json")
        if not p.exists():   # two backups in one second: the first holds the older values, keep it
            p.write_text(json.dumps(data, indent=1), encoding="utf-8")
        return p

    def restore(self, backup: Path):
        saved = dict(json.loads(Path(backup).read_text(encoding="utf-8"))["settings"])
        mode = saved.pop("pictureMode", None)   # never switch modes: only put this mode's values back
        now = self.read_settings(["pictureMode"]).get("pictureMode") if mode else None
        if mode and now != mode:
            raise RuntimeError(f"The backup is of picture mode {mode!r}, but the TV now shows {now!r}. "
                               f"Switch the TV to {mode!r}, then restore.")
        self.write_settings(saved)


def _norm(v):
    """'5', 5 and 5.0 are the same setting; lists compare element by element."""
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return v
