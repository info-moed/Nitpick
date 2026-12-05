"""Generate USB test-pattern video files the TV plays itself (SDR, HDR10, HLG, Dolby Vision*).

Why: a Mac can't send Dolby Vision or HDR10+, and its HDR10/HLG output may be altered by
macOS. Files played by the TV's own media player put the TV in the right picture memory
with exact code values.

Code values are computed here (numpy) as limited-range Y'CbCr with the correct matrix
(BT.709 for SDR, BT.2020 non-constant-luminance for HDR) and handed to ffmpeg as raw
frames, so no color conversion happens inside ffmpeg.

* Dolby Vision is EXPERIMENTAL: profile 8.1 RPUs generated with `dovi_tool` and muxed
  with `mkvmerge`. Whether your TV's USB player engages Dolby Vision for these files must
  be checked (DV badge on screen). HDR10+ files are not generated (see README).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import colormath as cm
from . import patches as pt
from .targets import TARGETS, Patch, gray

KR_KB = {"bt709": (0.2126, 0.0722), "bt2020": (0.2627, 0.0593)}
HDR_NITS = (50, 100, 203, 400, 600, 800, 1000, 1500, 2000, 4000, 10000)


def rgb_to_ycbcr_limited(rgb, matrix: str, bits: int) -> tuple[int, int, int]:
    """Non-linear R'G'B' in [0,1] -> limited-range integer Y'CbCr (ITU-R BT.709 / BT.2020 NCL)."""
    kr, kb = KR_KB[matrix]
    kg = 1 - kr - kb
    r, g, b = (float(v) for v in rgb)
    y = kr * r + kg * g + kb * b
    cb = (b - y) / (2 * (1 - kb))
    cr = (r - y) / (2 * (1 - kr))
    s = 1 << (bits - 8)
    Y = round((16 + 219 * y) * s)
    Cb = round((128 + 224 * cb) * s)
    Cr = round((128 + 224 * cr) * s)
    hi = (1 << bits) - 1
    return (min(max(Y, 0), hi), min(max(Cb, 0), hi), min(max(Cr, 0), hi))


def frame_yuv420(rgb, bg, window_pct: float, w: int, h: int, matrix: str, bits: int) -> bytes:
    """One planar 4:2:0 frame: centered window of rgb on a bg surround."""
    fy, fcb, fcr = rgb_to_ycbcr_limited(rgb, matrix, bits)
    by, bcb, bcr = rgb_to_ycbcr_limited((bg, bg, bg), matrix, bits)
    dt = np.uint16 if bits > 8 else np.uint8
    Y = np.full((h, w), by, dt)
    Cb = np.full((h // 2, w // 2), bcb, dt)
    Cr = np.full((h // 2, w // 2), bcr, dt)
    if window_pct >= 100:
        Y[:] = fy
        Cb[:] = fcb
        Cr[:] = fcr
    else:
        a = (window_pct / 100.0) ** 0.5
        ww, hh = int(w * a) // 2 * 2, int(h * a) // 2 * 2
        x0, y0 = (w - ww) // 2 // 2 * 2, (h - hh) // 2 // 2 * 2
        Y[y0:y0 + hh, x0:x0 + ww] = fy
        Cb[y0 // 2:(y0 + hh) // 2, x0 // 2:(x0 + ww) // 2] = fcb
        Cr[y0 // 2:(y0 + hh) // 2, x0 // 2:(x0 + ww) // 2] = fcr
    return Y.tobytes() + Cb.tobytes() + Cr.tobytes()


def _hdr10plus_inject(ffmpeg, hevc: Path, target: Path, frames: int, sig, td: str):
    """EXPERIMENTAL HDR10+ (ST 2094-40) metadata via hdr10plus_tool inject. MaxSCL is set to the patch's own
    level (below a typical TV peak) so the TV's dynamic tone mapping should leave the patch alone."""
    nits = [float(cm.pq_eotf(v)) for v in sig]
    peak = max(max(nits), 0.01)

    def u(n):  # ST 2094-40 luminance fields: 0.1 cd/m² units (verify with your TV's HDR10+ badge)
        return int(round(n * 10))
    scene = {"LuminanceParameters": {"AverageRGB": u(sum(nits) / 3),
                                     "LuminanceDistributions": {"DistributionIndex": [1, 5, 10, 25, 50, 75, 90, 95, 99],
                                                                "DistributionValues": [u(peak)] * 9},
                                     "MaxScl": [u(n) for n in nits]},
             "NumberOfWindows": 1, "TargetedSystemDisplayMaximumLuminance": 0, "SceneFrameIndex": 0, "SceneId": 0}
    meta = {"JSONInfo": {"HDR10plusProfile": "A", "Version": "1.0"},
            "SceneInfo": [dict(scene, SequenceFrameIndex=i, SceneFrameIndex=i) for i in range(frames)],
            "SceneInfoSummary": {"SceneFirstFrameIndex": [0], "SceneFrameNumbers": [frames]},
            "ToolInfo": {"Tool": "Nitpick", "Version": "0.9"}}
    mj = Path(td) / "hdr10plus.json"
    mj.write_text(json.dumps(meta), encoding="utf-8")
    inj = Path(td) / "p.hevc"
    subprocess.run(["hdr10plus_tool", "inject", "-i", str(hevc), "-j", str(mj), "-o", str(inj)], check=True)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(inj), "-c", "copy", "-tag:v", "hvc1",
                    "-movflags", "+faststart", str(target)], check=True)


def canonical_patches(fmt: str, accuracy: str = "standard") -> list[Patch]:
    """The patch grid shared by the generator and the app's USB mode (levels snap to these)."""
    tkey = {"sdr": "sdr_movie", "hdr10": "hdr_movie", "hdr10plus": "hdr_movie", "dv": "dv", "hlg": "hlg"}[fmt]
    t = TARGETS[tkey]
    bits = 8 if fmt == "sdr" else 10
    step = 2.5 if accuracy in ("reference", "supreme") else 5
    lv = sorted(set([i * step / 100 for i in range(int(100 / step) + 1)] + [0.01, 0.02, 0.03, 0.04, 0.075, 0.95, 0.98]))
    if t.eotf == "pq":
        lv = sorted(set(lv + [float(cm.pq_inverse_eotf(n)) for n in HDR_NITS]))
    out = [gray(v, bits) for v in lv]
    out += pt.colors(t, (0.25, 0.5, 0.75, 1.0), True, bits)
    if t.eotf == "pq":
        for n in (100, 200, 400, 500):
            amp = float(cm.pq_inverse_eotf(n))
            out += [pt.color(c, amp, bits) for c in pt.COLOR_VECS]
    out += pt.colorchecker(t, bits)
    if accuracy in ("thorough", "reference", "supreme"):
        out += pt.saturation_sweep(t, bits=bits)
    seen, uniq = set(), []
    for p in out:
        if p.pid not in seen:
            seen.add(p.pid)
            uniq.append(p)
    return uniq


def _x265_params(fmt: str, max_nits: int) -> str:
    base = "repeat-headers=1:range=limited:colormatrix={m}:colorprim={p}:transfer={t}"
    if fmt == "sdr":
        return base.format(m="bt709", p="bt709", t="bt709")
    if fmt == "hlg":
        return base.format(m="bt2020nc", p="bt2020", t="arib-std-b67")
    md = "master-display=G(8500,39850)B(6550,2300)R(35400,14600)WP(15635,16450)L({},1)".format(max_nits * 10000)
    return base.format(m="bt2020nc", p="bt2020", t="smpte2084") + f":hdr10=1:hdr10-opt=1:{md}:max-cll={max_nits},{max_nits//2}"


def generate(out_dir: str, fmt: str = "hdr10", window_pct: int = 10, seconds: int = 120, accuracy: str = "standard",
             w: int = 1920, h: int = 1080, background: float = 0.0, max_nits: int = 1000, only: list | None = None) -> dict:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "error": "ffmpeg not found (brew install ffmpeg)"}
    fmt = fmt.lower()
    if fmt == "hdr10plus" and not shutil.which("hdr10plus_tool"):
        return {"ok": False, "error": "HDR10+ needs hdr10plus_tool (brew install hdr10plus_tool, or the release binary "
                                      "from github.com/quietvoid/hdr10plus_tool)."}
    if fmt == "dv" and not (shutil.which("dovi_tool") and shutil.which("mkvmerge")):
        return {"ok": False, "error": "Dolby Vision needs dovi_tool and mkvmerge (brew install dovi_tool mkvtoolnix)."}
    tkey = {"sdr": "sdr_movie", "hdr10": "hdr_movie", "dv": "dv", "hlg": "hlg"}[fmt]
    t = TARGETS[tkey]
    bits = 8 if fmt == "sdr" else 10
    matrix = "bt709" if fmt == "sdr" else "bt2020"
    d = Path(out_dir).expanduser() / fmt.upper()
    d.mkdir(parents=True, exist_ok=True)
    fps = 24
    manifest = {"format": fmt, "window_pct": window_pct, "background": background, "files": {}}
    pats = canonical_patches("hdr10" if fmt == "hdr10plus" else fmt, accuracy)
    if only:
        pats = [p for p in pats if p.pid in only]
    total_seconds, seconds = seconds, min(seconds, 4)   # encode a short segment, loop it by stream copy
    for i, p in enumerate(pats):
        sig = t.signal_in_container(p.rgb)
        frame = frame_yuv420(sig, background, window_pct, w, h, matrix, bits)
        name = f"{i:03d}_{p.pid}"
        pix = "yuv420p10le" if bits == 10 else "yuv420p"
        target = d / (name + (".mkv" if fmt == "dv" else ".mp4"))
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "f.yuv"
            raw.write_bytes(frame)
            hevc = Path(td) / "v.hevc"
            enc = ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", _x265_params(fmt, max_nits) + ":lossless=1:log-level=error"]
            cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", pix, "-s", f"{w}x{h}", "-r", str(fps),
                   "-stream_loop", "-1", "-i", str(raw), "-t", str(seconds), *enc]
            if fmt == "dv":
                subprocess.run(cmd + ["-f", "hevc", str(hevc)], check=True)
                _dv_inject(hevc, target, seconds * fps, sig, td)
            elif fmt == "hdr10plus":
                subprocess.run(cmd + ["-f", "hevc", str(hevc)], check=True)
                _hdr10plus_inject(ffmpeg, hevc, target, seconds * fps, sig, td)
            else:
                tagv = ["-tag:v", "hvc1"]
                color = (["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"] if fmt == "sdr" else
                         ["-color_primaries", "bt2020", "-color_trc", "arib-std-b67" if fmt == "hlg" else "smpte2084",
                          "-colorspace", "bt2020nc"])
                subprocess.run(cmd + ["-color_range", "tv", *color, *tagv, "-movflags", "+faststart", str(target)], check=True)
        if total_seconds > seconds:
            looped = target.with_name(target.stem + ".loop" + target.suffix)
            loops = max(0, int(round(total_seconds / seconds)) - 1)
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-stream_loop", str(loops), "-i", str(target),
                            "-c", "copy", *(["-tag:v", "hvc1", "-movflags", "+faststart"] if target.suffix == ".mp4" else []),
                            str(looped)], check=True)
            looped.replace(target)
        manifest["files"][p.pid] = {"file": target.name, "label": p.label, "rgb_signal": list(map(float, sig))}
    if not only:
        _step_folders(d, manifest, fmt, accuracy)
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return {"ok": True, "dir": str(d), "count": len(pats)}


# ---------------------------------------------------------------------------
# Step folders: files numbered in the order Nitpick asks for them
# ---------------------------------------------------------------------------
def step_plan(fmt: str, accuracy: str = "standard") -> dict:
    """pid lists per wizard step, using the canonical grid (what USB mode snaps to)."""
    hdr = fmt != "sdr"
    g = lambda pct: gray(pct / 100, 8 if not hdr else 10).pid
    pqg = lambda nits: gray(float(cm.pq_inverse_eotf(nits)), 10).pid
    if hdr:
        levels = [pqg(n) for n in HDR_NITS]
        plan = {
            "03 Brightness and white (live)": [pqg(600)],
            "04 Peak and clipping": levels,
            "05 White balance 2-point": [g(30), pqg(600)],
            "06 EOTF tracking": [g(p) for p in range(10, 100, 10)],
            "07 Multipoint": [g(p) for p in range(100, 0, -5)],
            "08 Colors (CMS)": [f"{c}_{round(float(cm.pq_inverse_eotf(400))*100)}" for c in
                                ("red", "green", "blue", "cyan", "magenta", "yellow")],
            "09 HGiG check": levels,
        }
    else:
        plan = {
            "03 Brightness and white (live)": [g(100)],
            "04 Black and white levels": [g(p) for p in (0, 1, 2, 3, 4, 5, 7.5, 10, 90, 95, 98, 100)],
            "05 White balance 2-point": [g(30), g(80), g(100)],
            "06 Gamma": [g(p) for p in range(10, 100, 10)],
            "07 Multipoint": [g(p) for p in range(100, 0, -5)],
            "08 Colors (CMS)": [f"{c}_75" for c in ("red", "green", "blue", "cyan", "magenta", "yellow")],
        }
    plan = {"01 Start here (black)": [g(0)], "02 Baseline and final check": [], **plan}
    return plan


def _step_folders(d: Path, manifest: dict, fmt: str, accuracy: str):
    files = manifest["files"]
    known = set(files)
    plan = step_plan(fmt, accuracy)
    plan["02 Baseline and final check"] = [pid for pid in files][: 200]
    locs = {}
    for folder, pids in plan.items():
        fdir = d / folder
        fdir.mkdir(exist_ok=True)
        n = 0
        for pid in pids:
            if pid not in known:
                pid = _nearest(pid, files)
                if pid is None:
                    continue
            n += 1
            src = d / files[pid]["file"]
            name = f"{n:02d} {files[pid]['label']}{src.suffix}"
            shutil.copyfile(src, fdir / name)
            locs.setdefault(pid, []).append(f"{folder}/{name}")
    manifest["locations"] = locs
    manifest["steps"] = list(plan)


def _nearest(pid: str, files: dict):
    """Snap a requested gray/color pid to the nearest generated one of the same kind."""
    kind = pid.split("_")[0]
    try:
        want = float(pid.split("_")[-1])
    except ValueError:
        return None
    cands = [(abs(float(p.split("_")[-1]) - want), p) for p in files
             if p.split("_")[0] == kind and p.split("_")[-1].replace(".", "").isdigit()]
    return min(cands)[1] if cands else None


def usb_volumes() -> list[dict]:
    """Removable / external volumes on macOS (/Volumes), excluding the system disk."""
    out = []
    root = Path("/Volumes")
    if not root.is_dir():
        return out
    for v in sorted(root.iterdir()):
        try:
            if v.is_symlink() or not v.is_dir():
                continue  # the boot volume appears as a symlink to /
            st = shutil.disk_usage(v)
            out.append({"path": str(v), "name": v.name, "free_gb": round(st.free / 1e9, 1),
                        "writable": os.access(v, os.W_OK)})
        except OSError:
            continue
    return out


def copy_to_volume(pack_dir: str, volume: str) -> dict:
    src = Path(pack_dir).expanduser()
    if not (src / "manifest.json").exists():
        return {"ok": False, "error": "Make the pattern files first."}
    vol = Path(volume)
    if vol.parent != Path("/Volumes") or not vol.is_dir():
        return {"ok": False, "error": "Choose a USB stick under /Volumes."}
    dst = vol / "Nitpick Patterns" / src.name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return {"ok": True, "dest": str(dst)}


def _dv_inject(hevc: Path, target: Path, frames: int, sig, td: str):
    """EXPERIMENTAL Dolby Vision profile 8.1 via dovi_tool generate + inject-rpu, muxed with mkvmerge."""
    pq_max = int(round(max(sig) * 4095))
    cfg = {"cm_version": "V40", "profile": "8.1", "length": frames, "level6": {
        "max_display_mastering_luminance": 1000, "min_display_mastering_luminance": 1,
        "max_content_light_level": 1000, "max_frame_average_light_level": 400},
        "default_metadata_blocks": [{"Level1": {"min_pq": 0, "max_pq": max(pq_max, 62), "avg_pq": max(pq_max // 2, 1)}}]}
    cj = Path(td) / "dv.json"
    cj.write_text(json.dumps(cfg), encoding="utf-8")
    rpu = Path(td) / "rpu.bin"
    subprocess.run(["dovi_tool", "generate", "-j", str(cj), "-o", str(rpu)], check=True)
    inj = Path(td) / "dv.hevc"
    subprocess.run(["dovi_tool", "inject-rpu", "-i", str(hevc), "--rpu-in", str(rpu), "-o", str(inj)], check=True)
    subprocess.run(["mkvmerge", "-q", "-o", str(target), str(inj)], check=True)
