"""Logging for finding out what went wrong.

Everything goes to stderr – in the app that is ~/Library/Logs/Nitpick.log – and into a ring of recent lines that
the window, Save Diagnostics and an MCP client (nitpick_log) can read. Verbose logging adds every measurement,
every meter exchange and every request; it is a switch, remembered between launches. Home folder and account name
and the launch secret are replaced in what is handed out, so the lines can be shared.
"""
from __future__ import annotations

import collections
import getpass
import json
import logging
import re
import sys
from pathlib import Path

log = logging.getLogger("nitpick")
RECENT: collections.deque = collections.deque(maxlen=3000)
FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_ready = False


class _Ring(logging.Handler):
    def emit(self, record):
        try:
            RECENT.append(self.format(record))
        except Exception:  # noqa: BLE001 – logging must never break the app
            pass


def _settings_path() -> Path:
    from .tvdb import user_dir
    return user_dir().parent / "settings.json"


def _settings() -> dict:
    try:
        return json.loads(_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def verbose() -> bool:
    return bool(_settings().get("verbose_logging"))


def set_verbose(on: bool):
    s = _settings()
    s["verbose_logging"] = bool(on)
    p = _settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(s, indent=1), encoding="utf-8")
    log.setLevel(logging.DEBUG if on else logging.INFO)
    log.info("verbose logging %s", "on" if on else "off")


def setup(stream=None):
    """Once per process: stderr + the recent-lines ring, at the remembered level."""
    global _ready
    if _ready:
        return
    _ready = True
    fmt = logging.Formatter(FORMAT)
    for h in (logging.StreamHandler(stream or sys.stderr), _Ring()):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.propagate = False
    log.setLevel(logging.DEBUG if verbose() else logging.INFO)


def scrub(text: str) -> str:
    """Safe to share: no home folder, account name or launch secret (?t=…)."""
    text = re.sub(r"([?&]t=)[\w-]+", r"\1…", text)
    return text.replace(str(Path.home()), "~").replace(getpass.getuser(), "user")


def recent(lines: int = 200, problems_only: bool = False) -> list[str]:
    rows = [r for r in RECENT if not problems_only or " WARNING " in r or " ERROR " in r]
    return [scrub(r) for r in rows[-max(1, int(lines)):]]
