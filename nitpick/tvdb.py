"""TV menu/control database: loading, inheritance, per-year overrides, control expansion."""
from __future__ import annotations

import copy
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

BUILTIN_DIR = Path(__file__).parent / "tvdb"


def user_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Nitpick"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "nitpick"
    return base / "tvdb"


def deep_merge(base, patch):
    """Recursive merge. Dicts merge; lists and scalars replace; None deletes the key."""
    if not isinstance(base, dict) or not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _load_raw(extra_dirs=()) -> dict:
    raw = {}
    for d in [BUILTIN_DIR, user_dir(), *map(Path, extra_dirs)]:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            if p.name == "schema.json":
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                data["_file"] = str(p)
                data["_user"] = d != BUILTIN_DIR
                raw[data["id"]] = data
            except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:  # no "id", or not an object
                print(f"[tvdb] skipping {p}: {e}", file=sys.stderr)
                continue
    return raw


def _resolve(pid: str, raw: dict, seen=()) -> dict:
    d = raw[pid]
    parent = d.get("extends")
    if parent:
        if parent in seen or parent not in raw:
            raise ValueError(f"bad extends chain at {pid} -> {parent}")
        base = _resolve(parent, raw, seen + (pid,))
        child = {k: v for k, v in d.items() if k != "extends"}
        merged = deep_merge(base, child)
        merged["years"] = d.get("years", base.get("years"))
        merged["models"] = d.get("models", base.get("models"))
        merged["sources"] = list(dict.fromkeys(base.get("sources", []) + d.get("sources", [])))
        merged["notes"] = base.get("notes", []) + d.get("notes", [])
        return merged
    return copy.deepcopy(d)


@dataclass
class Control:
    cid: str
    label: str
    path: str
    min: float
    max: float
    default: float
    confidence: str = "moderate"
    notes: str = ""
    direction: str = ""

    def to_dict(self):
        return self.__dict__.copy()


@dataclass
class TVProfile:
    data: dict
    year: int | None = None
    controls: dict = field(default_factory=dict)

    @property
    def id(self):
        return self.data["id"]

    @property
    def name(self):
        return self.data["name"]

    @property
    def is_oled(self) -> bool:
        return self.data.get("display_tech") in ("woled", "qdoled")

    def mode(self, key: str) -> dict:
        return self.data.get("modes", {}).get(key, {})

    def modes(self) -> list[str]:
        return list(self.data.get("modes", {}).keys())

    def priors(self) -> dict:
        from .guidance import DEFAULT_PRIORS
        p = dict(DEFAULT_PRIORS)
        p.update(self.data.get("priors", {}))
        return p

    def setup_items(self, mode_key: str) -> list[dict]:
        m = self.mode(mode_key)
        items = list(m.get("setup", []))
        drop = set(m.get("setup_remove", []))
        return [i for i in items if i.get("item") not in drop]

    def notes_for(self, mode_key: str | None = None) -> list[str]:
        out = []
        src = list(self.data.get("notes", []))
        if mode_key:
            src += self.mode(mode_key).get("notes", [])
        for n in src:
            if isinstance(n, str):
                out.append(n)
            elif not n.get("years") or self.year is None or self.year in n["years"]:
                conf = n.get("confidence")
                out.append(n["text"] + (f"  [{conf} confidence]" if conf and conf != "high" else ""))
        return out

    def controls_for_mode(self, mode_key: str) -> dict:
        return {cid: c for cid, c in self.controls.items() if _mode_ok(self, cid, mode_key)}

    def to_dict(self):
        return {"id": self.id, "name": self.name, "year": self.year, "brand": self.data.get("brand"),
                "modes": self.modes(), "formats": self.data.get("formats", {}),
                "menus": self.data.get("menus", {}), "display_tech": self.data.get("display_tech"),
                "meter_correction": self.data.get("meter_correction", "")}


def _mode_ok(profile: TVProfile, cid: str, mode_key: str) -> bool:
    fam = cid.split(".")[0]
    spec = profile.data["controls"].get(fam) or {}
    modes = spec.get("modes")
    return not modes or mode_key in modes


def _expand_controls(data: dict) -> dict:
    out: dict[str, Control] = {}
    for key, spec in (data.get("controls") or {}).items():
        if not spec:
            continue
        fam = spec.get("family")
        conf = spec.get("confidence", "moderate")
        lo, hi, de = spec.get("min", -50), spec.get("max", 50), spec.get("default", 0)
        if fam == "wb2":
            chans = spec.get("channels", ["Red", "Green", "Blue"])
            kl = spec.get("kind_labels", {"offset": "Offset", "gain": "Gain"})
            for ch_name, ch in zip(chans, "rgb"):
                for kind in ("offset", "gain"):
                    cid = f"wb2.{ch}_{kind}"
                    path = spec["path"].format(ch=ch_name, kind=kl[kind])
                    out[cid] = Control(cid, f"{ch_name} {kl[kind]}", path, lo, hi, de, conf, spec.get("notes", ""))
        elif fam == "wbmp":
            chans = spec.get("channels", ["Red", "Green", "Blue"])
            for pt in spec.get("points", []):
                for ch_name, ch in zip(chans, "rgb"):
                    cid = f"wbmp.{pt:g}.{ch}"
                    path = spec["path"].format(pt=f"{pt:g}", ch=ch_name)
                    out[cid] = Control(cid, f"{pt:g}% {ch_name}", path, lo, hi, de, conf, spec.get("notes", ""))
                if spec.get("has_luminance"):
                    cid = f"wbmp.{pt:g}.lum"
                    out[cid] = Control(cid, f"{pt:g}% Luminance", spec["path"].format(pt=f"{pt:g}", ch="Luminance"),
                                       lo, hi, de, conf)
        elif fam in ("cms_rgb", "cms_lch"):
            chans = spec.get("channels")
            keys = ["r", "g", "b"] if fam == "cms_rgb" else ["lum", "sat", "hue"]
            for color in spec.get("colors", []):
                for ch_name, k in zip(chans, keys):
                    cid = f"cms.{color.lower()}.{k}"
                    path = spec["path"].format(color=color, ch=ch_name)
                    out[cid] = Control(cid, f"{color} {ch_name}", path, lo, hi, de, conf, spec.get("notes", ""),
                                       spec.get("direction", ""))
        else:
            out[key] = Control(key, spec.get("label", key), spec.get("path", ""), lo, hi, de, conf,
                               spec.get("notes", ""), spec.get("direction", ""))
    return out


def cms_style(profile: TVProfile) -> str | None:
    spec = profile.data.get("controls", {}).get("cms")
    return {"cms_rgb": "rgb", "cms_lch": "lch"}.get(spec.get("family")) if spec else None


def wbmp_points(profile: TVProfile) -> list[float]:
    spec = profile.data.get("controls", {}).get("wbmp")
    return list(spec.get("points", [])) if spec else []


class TVDatabase:
    def __init__(self, extra_dirs=()):
        self.raw = _load_raw(extra_dirs)

    def list(self) -> list[dict]:
        out = []
        for pid, d in sorted(self.raw.items()):
            out.append({"id": pid, "brand": d.get("brand"), "name": d.get("name"), "years": d.get("years", []),
                        "user": d.get("_user", False)})
        return out

    def get(self, pid: str, year: int | None = None) -> TVProfile:
        data = _resolve(pid, self.raw)
        if year is None and data.get("years"):
            year = max(data["years"])
        for ov in data.get("year_overrides", []):
            if year in ov.get("years", []):
                data = deep_merge(data, ov["patch"])
        prof = TVProfile(data, year)
        prof.controls = _expand_controls(data)
        return prof
