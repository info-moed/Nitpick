# Nitpick

**Guided TV calibration for Samsung and LG TVs, on a Mac.**

[![Tests](https://github.com/info-moed/Nitpick/actions/workflows/tests.yml/badge.svg)](https://github.com/info-moed/Nitpick/actions/workflows/tests.yml)
[![License: GPL v3](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

Your Mac shows test patches on the TV. A USB colorimeter measures them. Nitpick then tells you
**exactly which control in the TV's menu to change, and by how many clicks**, measures again, and
repeats until each step is within tolerance.

There are no 3D LUTs and nothing is loaded into the TV. Everything is done with the TV's own
controls (brightness, 2-point and 20/22/24-point white balance, gamma, color management), so the
result works in every picture mode, including the low-lag Game modes.

![Nitpick's final check: before/after scores and a checklist that links each problem to the step that fixes it](docs/images/final-check.png)

Website with the full guide: **<https://info-moed.github.io/Nitpick/>**

## Contents

- [Why Nitpick](#why-nitpick)
- [Status: 0.9, not yet 1.0](#status-09-not-yet-10)
- [A session in pictures](#a-session-in-pictures)
- [How it works](#how-it-works)
- [What you need](#what-you-need)
- [Quick start](#quick-start)
- [Using the app](#using-the-app)
- [Drive it from an MCP client](#drive-it-from-an-mcp-client)
- [Before 1.0: what was checked and fixed](#before-10-what-was-checked-and-fixed)
- [Reference](#reference)
- [Credits and licenses](#credits-and-licenses)

## Why Nitpick

Calibrating a TV by hand means reading a chart, guessing which of dozens of menu values to nudge, and
measuring again. Nitpick does the reading and the guessing:

- **Exact moves, not charts.** Every suggestion is a card: the control, old value → new value, which
  way to press and how many times, and the menu path to get there.
- **It learns your TV.** Each re-test compares what a change was predicted to do with what it did, so
  the next suggestion fits this panel, including controls that work backwards or run out of range.
- **Five accuracy levels**, from a 5-minute Quick pass to an 8-hour Supreme run, with a time estimate
  based on how fast your meter really reads.
- **SDR, HDR10, HLG, and (experimental) Dolby Vision and HDR10+**, for Movie and Game modes, with an
  HGiG check for consoles.
- **The right meter correction, picked for you.** Choose the panel type (QD-OLED, WOLED, tandem OLED,
  QLED, QNED, LED) and Nitpick applies the best installed correction and says when it is only the
  closest match.
- **LG TVs can be set over the network.** Nitpick reads the TV's values, backs them up, sets the new
  ones, checks each one was taken, and can restore the originals.
- **My TVs.** Every finished calibration is saved under the TV's name with all its settings, and
  Nitpick reminds you when a re-check is due.
- **Demo Mode.** The whole app runs against a simulated TV, so you can try it with no meter and no TV.
- **Private by design.** It listens on this Mac only, every request needs a per-launch secret, and
  diagnostics files have your home folder and account name removed.

## Status: 0.9, not yet 1.0

Nitpick is new, and this section is meant to be read.

| | |
|---|---|
| **Works and is tested** | The color math, the solver, whole calibrations against a deliberately mis-calibrated simulated TV, the app bundle, the MCP server, LG network control against a stand-in TV, failure handling (meter dropouts, misreads, Stop). 101 automated tests run on every push. |
| **First real-hardware run** | One SDR calibration of a real LG OLED with a real meter, with Nitpick setting the TV over the network: the meter, the pattern window and LG network control worked; the score went up and every multipoint point reached its target. |
| **Not yet run on real hardware** | The Mac's HDR output and the automatic HDR switch, the one-run automatic calibration, Dolby Vision and HDR10+ pattern files, PGenerator, automatic TV detection. |
| **Built and run on** | One Apple silicon Mac with macOS 27. Intel Macs and older macOS versions are untested. |

1.0 will be tagged after the hardware tests. Until then, check the first change Nitpick suggests
against your TV's menu, and see [What's tested](https://info-moed.github.io/Nitpick/status.html).

## A session in pictures

| | |
|---|---|
| ![Welcome screen with three experience levels](docs/images/welcome.png) **1. Pick your level.** Guided explains everything; Expert shows all the data. | ![Choosing the TV family, model year and panel type](docs/images/panel-type.png) **2. Pick the TV and panel type.** The meter correction follows automatically. |
| ![Live red, green and blue bars while adjusting white](docs/images/live-adjust.png) **3. Adjust live.** Bars and brightness update while you press the remote. | ![White balance step listing the exact changes to make on the TV](docs/images/white-balance.png) **4. Make the listed changes.** Then press re-test to see predicted against actual. |
| ![Final check with accuracy and panel scores](docs/images/final-check.png) **5. Final check.** Before/after scores and a checklist that points at what is left. | ![My TVs drawer with a saved calibration and its settings](docs/images/my-tvs.png) **6. Saved under the TV's name**, with every setting and a re-check date. |

All six screenshots were taken in Demo Mode.

## How it works

1. **Measure.** The Mac draws a patch, the meter reads it through ArgyllCMS, and Nitpick turns the
   reading into errors that are zero when the picture is on target (too much red at 80 % gray, gamma
   too high, blue too saturated).
2. **Solve.** Each TV profile says roughly what one click of each control does. Nitpick solves for the
   smallest set of whole-number moves that brings the errors to zero and predicts the result.
3. **You make the moves** with the remote (or Nitpick sets them on an LG), then it measures again.
4. **Learn.** The difference between predicted and measured corrects Nitpick's picture of this TV, so
   two or three rounds usually settle a step.

The steps run in the order that keeps later ones from undoing earlier ones: meter check, baseline,
brightness and white, black and white levels, 2-point white balance, gamma, multipoint white
balance, color management, final check. The math is under [Reference](#adjustment-math-pseudocode),
and [How it works](https://info-moed.github.io/Nitpick/how-it-works.html) on the website explains it
in plain language.

## What you need

- A Mac connected to the TV by HDMI as an **extended** display (not mirrored).
- A colorimeter that ArgyllCMS supports: the Calibrite Display Plus HL and the rest of the i1Display
  family.
- [ArgyllCMS](https://www.argyllcms.com) (free, `brew install argyll-cms`) and Python 3.12 or 3.13.
- A Samsung (2019–2026) or LG (2020–2026) TV. Other brands are not supported.

## Quick start

Nitpick is built from source.

```bash
git clone https://github.com/info-moed/Nitpick.git
cd Nitpick
scripts/setup_macos.sh                      # Homebrew: argyll-cms, ffmpeg (+ optional DV/HDR10+ tools), Python venv
./.venv/bin/python -m nitpick --simulate    # try the whole app with a virtual TV, no hardware
./.venv/bin/python -m nitpick               # real session
scripts/build_app.sh                        # dist/Nitpick.app – self-contained, drag to /Applications
```

1. Connect the TV by HDMI as an **extended** display (System Settings → Displays → *Extended*, not mirrored), native resolution, 60 Hz. Nitpick refuses to start a session if it can't find the TV as a separate screen.
2. Plug in the meter and put it flat on the center of the screen (tape the cable).
3. In the Nitpick window, name the TV, choose its profile (detected from the TV's EDID), year, panel type, mode, accuracy, room and white target, and press **Start**.
4. Follow the steps. Every suggestion shows the menu path; press **I made the changes – re-test** after changing the TV.

## Using the app

* **Experience level** (top left, switch any time): **Guided** – plain language, one step at a time, simple verdicts (“Excellent – invisible to the eye”); **Standard** – key numbers and charts; **Expert** – all settings on one page, raw XYZ, read counts/repeatability, solver internals, an editable table of the TV's current values, keyboard shortcuts (<kbd>M</kbd> measure, <kbd>R</kbd> re-test, <kbd>N</kbd> next, <kbd>B</kbd> back, <kbd>L</kbd> live, <kbd>?</kbd> help).
* **First run**: five questions (level, TV – auto-detected, what to calibrate, time/room/brightness, equipment check with fix-it hints for the meter, Mac HDR toggle and video LUT).
* **Every adjustment** is a tick-off card: control, old → new value, which way to press and how many times, and the menu path as breadcrumbs. The bottom bar always holds the one thing to do next (Measure / Re-test / Next).
* **Mac app**: its own window, Dock icon and menus. **File › Demo Mode** runs everything against a virtual TV (no meter needed; demo TVs and sessions are kept apart from your real ones); **File › Save Session / Save Report**; open a report and use **File › Print…** to save it as a PDF. Nitpick plays a sound and bounces its Dock icon (with a **!** badge) whenever it needs you – move the meter, start a USB file – and when a long step finishes, so you can stay at the TV with the remote. While it measures, the Mac and the TV won't go to sleep. Every finished step is autosaved to `~/Library/Application Support/Nitpick/sessions/` (**File › Open Sessions Folder**).
* **Stop** (button while measuring, or **File › Stop Measuring** ⌘.) ends a run – also one waiting for you to move the meter or start a file. Nothing half-measured is kept.
* **Continue where you left off**: the first screen lists your recent sessions; pick one to restore its results, TV values, panel type, meter correction and what Nitpick learned about your TV, and carry on at the next unfinished step.
* **My TVs**: name each TV (Den room, Kitchen, Bedroom …). Every finished calibration is saved under that name – the picture mode to select, scores, checklist and every TV setting with its menu path, one per mode – and Nitpick tells you when each TV is due for a re-check (OLED ≈3 months after the first calibration, then every 6; LCD every 6, then yearly). **📺 My TVs** lists, renames and removes them.
* **LG network control**: connect to an LG over your home network (equipment step) and **⚡ Set on TV & re-test** sets white balance (2-point and 22/24-point), color management, OLED Pixel Brightness, Brightness and Contrast for you, via [bscpylgtv](https://github.com/chros73/bscpylgtv). Nitpick keeps the TV's network address under its name in My TVs and connects by itself next time. It reads the TV's values first, saves a backup of that picture mode, checks every value it sets, and **Restore the TV's original settings** puts back what the TV had before Nitpick first changed that picture mode, also after a restart.
* **One run on an LG (⚡ Calibrate automatically)**: with the TV connected over the network, Nitpick does every measuring step by itself – measure, set the change on the TV, measure again – then the final check, and files it in My TVs. Each step, point and color keeps its best result: two changes in a row that don't help, and the best values go back. With **Then every other mode, one after the other** (on by default), each finished mode is saved and the next one starts by itself after a 10-second countdown you can stop: SDR Movie → SDR Game → HDR10 Movie → HDR10 Game. Nitpick switches the LG's picture mode itself (Filmmaker or Expert, Game Optimizer, HDR Filmmaker, HDR Game). For HDR it asks you – with its own sound – to turn on HDR for the TV in System Settings › Displays, sees when you have (another sound) and carries on; it checks the Mac's HDR signal first and stops if it is wrong. The mode and the TV's picture mode show at the top right. The setup checklist and the meter check stay with you. While it runs, two progress bars show the whole run and the current step, with time left and how long ago the meter last answered (green, then yellow while a dark patch takes its time, red if the meter has gone quiet). The warm-up ends once the brightness has been steady for a minute, and a tick skips it when the TV has been on for a while.
* **Resume**: an automatic run remembers how far it got. If it fails or is stopped – or Nitpick is closed and the session continued later – **▶ Resume from …** carries on at the step that didn't finish, keeping the starting measurement and everything already done.
* **TV connection**: before an automatic run Nitpick checks that the TV accepts changes and is in the right picture mode, and stops before measuring if not. A TV that has forgotten the pairing is asked to allow Nitpick again; if the connection is lost, the window says so with **Connect to the TV again**.
* **Before & after chart**: in **📺 My TVs**, each TV has **📊 Before & after chart** – accuracy before and after for every mode, the measured errors with how much better each got, and every setting Nitpick changed (before → after, with its menu path) – and **⬇ Download** saves that page plus the same data as a CSV spreadsheet (one row per number or setting) to your Downloads folder.
* **Quick check**: when a TV from My TVs is plugged in, the start screen recognises it (from its HDMI identity data) and offers **▶ Quick check** – about two minutes, nothing on the TV changes – then **⚡ Fix automatically** for just what it found, on an LG connected over the network.
* **Where the meter sits**: in the setup step (or **📍 Move or resize the box** on any step) drag the white box to where the meter is on the TV, use the arrows, or change its size; the TV shows it while you move it.
* **Home**: ⌂ Home (or the Nitpick name) leaves the calibration for the start screen; **Finish ✓** on the last step does the same and opens My TVs. Finished steps stay in the autosave.
* **Troubleshooting**: Help › Verbose Logging logs every measurement, meter answer, request and TV write to `~/Library/Logs/Nitpick.log`. When a step fails, Nitpick stops right there and saves a diagnostics zip (home folder and account name removed); Help › Save Diagnostics makes one any time.
* **Mac only**: the wizard is served on 127.0.0.1 only and every request needs a secret the app gets at launch, so web pages in your browser can't control it. `python -m nitpick --browser` still opens it in a browser tab.
* **Help**: ⓘ buttons explain ΔE, nits, gamma, D65, CCSS…; color is never the only signal (✓ ⚠ ✗); A+/A− text size; dark mode follows macOS.

## Drive it from an MCP client

Nitpick includes a Model Context Protocol (MCP) server, so an MCP-capable assistant can run the calibration with you: it starts the session, runs each step, reads you the exact TV moves, records what you changed and re-tests. Keep **Nitpick open** – the MCP server is a small bridge that drives the open app, so the window, the meter and the TV pattern stay shared and the window follows along.

Register it in your MCP client as a stdio server – command `/Applications/Nitpick.app/Contents/MacOS/Nitpick`, argument `--mcp`. In the common JSON config format (`mcpServers`):

```json
"nitpick": {"command": "/Applications/Nitpick.app/Contents/MacOS/Nitpick", "args": ["--mcp"]}
```

(Use the path where Nitpick.app actually is; from source: `.venv/bin/python -m nitpick --mcp`.) Tools: `nitpick_info`, `nitpick_start_session`, `nitpick_status`, `nitpick_run_step`, `nitpick_continue` (after moving the meter / starting a USB file), `nitpick_wait`, `nitpick_stop`, `nitpick_apply_suggestion`, `nitpick_set_values`, `nitpick_save_report`, `nitpick_my_tvs`, `nitpick_tv_connect`, `nitpick_tv_restore`, `nitpick_log`, `nitpick_set_verbose`, `nitpick_save_diagnostics`. The app writes its local address and per-launch secret to `~/Library/Application Support/Nitpick/connection.json`, readable only by you; nothing listens on the network.

## Before 1.0: what was checked and fixed

Before any hardware testing, the code went through two rounds of checks without hardware. Both
found real bugs, and all of them are fixed and covered by tests.

**Round 1: end-to-end and failure testing.** A full calibration was run through the built app over
MCP with no window, and a stand-in `spotread` was made to answer late, quit and hang.

| Found | Now |
|---|---|
| A meter answer that arrived after the time limit was recorded as the *next* patch's reading | The meter program is restarted after any failed reading, so a reading always belongs to the patch on screen |
| Stop could not interrupt a reading that hung (up to 40 s) | Stop ends it within a few seconds |
| A meter that dropped out gave an unclear error | It says to check the USB cable, and recovers when the meter is back |
| Live adjust in Demo Mode kept every reading (1.3 GB in 20 s) | The latest 5,000 are kept; memory stays flat |
| The app would not start without a `~/Library/Logs` folder | The folder is created; the log starts over at 20 MB |
| An LG TV's white balance point count was never compared with the chosen model year | A mismatch is refused, with the year to choose instead |
| `nitpick_log` over MCP always failed; a mistyped color or level gave a bare error | Both fixed; the error lists the valid choices |

**Round 2: a full code audit for 1.0.** Sixteen findings, most important first:

| Found | Now |
|---|---|
| Samsung 2020 sets could not start a Quick or Standard session | Fixed; a test starts every profile, year, mode and accuracy level |
| A continued session dropped its meter correction and TV name | Both are saved with the session and restored |
| Demo Mode results were saved next to real ones, and a real session could start from demo values | Demo TVs and sessions live in their own files |
| One failed reading threw away a whole sweep, hours in the longest mode | A failed reading is tried up to three times; never after Stop |
| A new session could start while a step was still measuring | Refused until the step is stopped |
| The autosave was overwritten in place | Written to a temporary file, then renamed |
| A failed LG change left Nitpick and the TV out of step | Nitpick reads the TV again |
| LG Restore forgot the original values after a new session or a restart | It uses the oldest backup of that TV and picture mode |
| A bright patch that read no light gave a cryptic error | One clear message, at the moment it is read |
| Steps before a session, a wrong LG model year, a damaged My TVs file | Clear messages; the damaged file is set aside, not overwritten |
| Tests only ran on one Mac; the version number lived in two files; docs promised untested platforms; 5,000 unused lines of vendored code | Tests run on GitHub on every push; one version number; docs say what was tested; the vendored code is trimmed to what is used, with identical results |

What these rounds could not cover is the hardware itself. That is the next stage, and the reason the
version is still 0.9.

## Reference

### Install and verify ArgyllCMS + the meter

**Install** – `brew install argyll-cms` (the setup script does this). Alternatively download the macOS build from <https://www.argyllcms.com> and put its `bin` folder on your PATH (Nitpick also looks in `~/Argyll_V*/bin`). The current ArgyllCMS release at the time of writing is V3.5.0 (Feb 2026); Homebrew may lag behind.

**Verify the meter** (Terminal):

```bash
spotread -?            # the usage text lists instruments, e.g.  1 = 'usb:/bus.. (Calibrite ...)'
spotread -?  -Yy       # Argyll ≥ 3.2: also lists the meter's built-in display-type calibrations (-y keys)
spotread -c 1 -y l     # interactive: space = read, q = quit
```

Checks to do once:

| Check | How | Good result |
|---|---|---|
| Detected | `spotread -?` shows the meter | listed on a port |
| Repeatability | 10 reads of a white window, same position | Y spread < 0.5 %, xy within ±0.0005 |
| Low light | read 0 % black | finishes (can take several seconds – adaptive integration) and is stable |
| High light | HDR 10 % window at peak | no saturation error; the HL range covers bright mini-LED peaks |
| Correction effect | read white with and without your CCSS (`-X file.ccss`) | xy changes by a plausible amount; use the corrected one |

Support status: ArgyllCMS drives the X-Rite/Calibrite i1Display-3 family (i1Display Pro/Plus, ColorChecker Display/Pro/Plus) natively; the HL models belong to that family. **Confirm your HL unit with `spotread -?`** – if it isn't listed, update ArgyllCMS.

**Spectral correction (CCSS/CCMX) – the single biggest accuracy factor.** A colorimeter without the right correction for your panel technology can be several ΔE off on white alone; no amount of measuring time fixes that.

* Samsung QLED / Neo QLED: a quantum-dot LCD (QD-LCD) CCSS.
* LG WOLED: a WOLED (WRGB) CCSS – Calibrite PROFILER's OLED family ("primaries R, G, B, White") is one. **Tandem panels** ("Primary RGB Tandem": 2025 G5/M5, 2026 sets such as the C6H) emit a different spectrum: pick the *Tandem OLED* panel type and Nitpick uses a correction measured on a tandem panel; with none installed it uses the WOLED one and says it's only the closest. Exact: a CCSS measured on a tandem panel, or a CCMX made with a spectrophotometer on your own set (`ccxxmake`).
* Sources: the corrections that ship with Calibrite PROFILER (ArgyllCMS's `oeminst` tool installs vendor corrections), the DisplayCAL community colorimeter-corrections database, or make a CCMX with a spectro (`ccxxmake`).
* **Panel type sets the correction automatically.** Under the TV and year you pick the panel type – Samsung: QD-OLED, OLED with an LG panel (some S90/S85 sizes), QLED / Neo QLED, LED / Crystal UHD; LG: OLED, tandem OLED (G5, M5, 77/83" C6H …), QNED, LED / NanoCell / UHD. Nitpick then applies the installed correction measured on the closest TV: same panel type, nearest model year (for LCDs, same brand first), real-TV measurements before generic families. It says plainly when a correction is only the closest.
* **Per-model corrections** come from the community "ColorChecker-i1D3 Spectral CVS Files" pack (Light Illusion forum, compiled by ConnecTED; spectroradiometer measurements of real TVs – no license is stated, so Nitpick never ships it). `python3 scripts/import_corrections.py <unzipped pack>` converts the chosen files (e.g. LG 77C6H measured with a CR-300; Samsung S95B–S95H; QN90A–QN90F; LG C1–C5, B6, G5; LG QNED80) to ArgyllCMS .ccss, installs them with `oeminst`, and puts cross-check files (LG 83G6, 65G6, Samsung 65S95H, LG C5) in `~/Library/Application Support/Nitpick/corrections-crosscheck`. To see how much the choice matters on your meter, read the same white patch with `spotread -X <file>` for two of them and compare xy. See [Meter corrections](https://info-moed.github.io/Nitpick/meter-corrections.html) on the website for sources and trust.

### Workflow (what each step does)

| Step | What happens | Gate |
|---|---|---|
| Setup checklist | Exact menu paths to turn processing off (from the TV database); Mac checks: extended display, video-LUT linear, HDR toggle, Night Shift | – |
| Meter check | 5 reads of white + 1 of black: catches the meter off the screen (< 5 nits), readings that jump (> 0.5 %), light leaking under it (OLED black > 0.05 nits; LCD contrast < 300:1) | no problems found |
| Panel uniformity | Window moved over a 3×3/5×5 grid; you move the meter | feeds the panel score |
| Warm-up | 50 % gray until luminance drifts < 0.5 % over ~5 min | – |
| Baseline | “Before” sweep (gray + colors, more patches in longer profiles) | – |
| Interactive adjustment | DisplayCAL-style **live** RGB bars, luminance vs target, ΔE to D65, CCT/Duv, plus the exact Backlight / R-G-B Gain moves (from the profile's per-click effects – readings arrive while you're still pressing the remote, so this step doesn't learn; if a color's gain is already at maximum, Nitpick holds that color and lowers the others) | ΔE white ≤ 1, luminance within ±3 % (if you set nits) |
| Black/white levels | 0–10 % and 90–100 % steps: crush, lift, clipping, per-channel clipping, HDMI range mismatch | all steps distinct |
| 2-point WB | Offsets at 30 %, Gains at 80 % (configurable), solved together | grayscale color ΔE00 ≤ 1.5 |
| Gamma / EOTF | Global gamma slider (SDR) or ST.2084 slider (HDR) | |Δγ| ≤ 0.10 / ±10 % |
| Multipoint WB | Top-down (100 % first, because it defines white), R/G/B per point incl. luminance tracking; skipped points interpolated | ΔE00 ≤ 1.5 |
| CMS | 75 % primaries & secondaries: Samsung R/G/B-per-color or LG Luminance/Saturation/Tint | ΔE00 ≤ 2 (SDR), 3 (HDR) |
| Verify | Final sweep, scores, **final checklist** (grays, gamma/EOTF, colors, white level: ✓✓ Reference / ✓ Good / ⚠ Needs work, the worst spot, and a button to the exact step and point that fixes it – e.g. *Fine white balance – 20%* or *Color accuracy – blue*), HTML report (prints to PDF) | – |

**Brightness choice.** Leave *SDR white target* empty for **maximum brightness**: you keep Backlight/OLED light at max, and white balance holds green (≈72 % of luminance) and moves red/blue. If a channel runs out of headroom (clips) Nitpick detects it, holds that channel instead and lowers the others – the only way to reach D65 at maximum. Enter a number (e.g. 300) to target that white level: Nitpick adds Backlight/Brightness moves and then never pushes a channel up.

**Room.** Dark (< 5 lux) → BT.1886; dim → 2.3; bright (> 50 lux) → 2.2 with a higher suggested white. If you know the room's lux, enter it and Nitpick picks the preset. In bright rooms, do the black-level step with lights off: ambient light leaking under the meter inflates near-black readings.

**Accuracy profiles** (estimates are recomputed from your meter's real read times):

| Profile | Typical time | What it adds |
|---|---|---|
| Quick | ~5 min | baseline, live adjust, 2-point, gamma, 1 read/patch |
| Standard | ~25 min | levels, multipoint every 2nd point, CMS, 2 reads |
| Thorough | ~1 h | 15 min warm-up, 5 % gray steps, ColorChecker, drift tracking, 3 reads |
| Reference | ~2 h | 30 min warm-up, 2.5 % steps, saturation sweeps, 7 reads (trimmed mean) |
| Supreme | up to 8 h | 45 min warm-up, 9-level RGB cube (729) + all the above, 9 reads, drift correction every 8 patches |

Beyond ~1 hour, meter correction (CCSS/CCMX) and panel stability limit accuracy more than extra readings do.

**OLED safety.** On OLED profiles Nitpick inserts a 25 % gray full-field every ~45 s (as Calman's LG workflow does) so auto-dimming doesn't skew readings, and long runs avoid leaving bright static windows up.

### Modes and signal paths

| Mode | Best pattern source | Notes |
|---|---|---|
| SDR Movie / Game | **This Mac** | Patches use the display's own ColorSync space → identity conversion. Nitpick checks the GPU video LUT is linear. HDR toggle OFF. |
| HDR10 Movie / Game | **USB files** (bit-exact) or Mac (experimental) | Mac path needs System Settings → Displays → HDR ON; run **Check HDR signal path** – if macOS alters PQ levels, use USB files. |
| HLG | USB files or PGenerator | |
| **Dolby Vision** (LG) | **PGenerator on a Raspberry Pi 4** (real DV, low-latency DV with RPU) or USB files (experimental) | A Mac's HDMI port cannot emit Dolby Vision. |
| **HDR10+** (Samsung) | USB files (experimental, needs `hdr10plus_tool`) | Samsung uses its HDR picture memory for HDR10+ on most models – verify with an HDR10+ pass. |

**Making Dolby Vision and HDR10+ work with a Mac**

* **PGenerator (recommended for DV):** flash PGenerator / PGenerator+ (free, open source) onto a Raspberry Pi 4, connect the Pi's HDMI to the TV and the Pi to your network, choose *Pattern source → PGenerator* and enter its IP. Nitpick switches the Pi into SDR / HDR10 / HLG / Dolby Vision output itself (protocol from the GPL `pgen_client` project) – the Mac stays in charge of everything else.
* **USB pattern files:** *Generate pattern files…* writes lossless HEVC files with exact limited-range code values (verified by decoding: e.g. HDR10 50 % gray = Y′ 502, 100 % = 940) plus a manifest. Copy to a USB stick, play on the TV; Nitpick tells you which file to start for each measurement. DV files (profile 8.1 via `dovi_tool` + `mkvmerge`) and HDR10+ files (`hdr10plus_tool`) are **experimental** – confirm the TV shows the Dolby Vision / HDR10+ badge.
* Not used: AirPlay to an Apple TV (recent tvOS reportedly tone-maps AirPlayed HDR to SDR).

**USB pattern pack (HDR10, HLG, Dolby Vision*, HDR10+*)** – in setup choose *USB pattern files*: **Make files** → **Copy to USB stick** → plug the stick into the TV. The pack has one folder per step (`04 Black and white levels`, `05 White balance 2-point`, …) with files numbered in the order Nitpick measures them. During calibration Nitpick shows the exact folder and file (“USB › Nitpick Patterns › HDR10 › 05 White balance 2-point › 02 …”); start it on the TV and press **Playing – measure**. Files are lossless HEVC with exact code values (verified by decoding), 2 minutes long (a 4-second lossless segment looped by stream copy). \*Dolby Vision (profile 8.1, `dovi_tool` + `mkvmerge`) and HDR10+ (`hdr10plus_tool`) packs are experimental: the metadata follows those tools' documented formats but hasn't been played on a TV yet – check for the Dolby Vision / HDR10+ badge.

**HDR gaming step (HGiG)** – in HDR Game modes Nitpick explains HGiG, asks what you prefer (accuracy / balanced / maximum pop), your console and how your game handles HDR (uses console calibration, has a peak slider, neither, not sure – with a web-search button for the game), then recommends HGiG, static or dynamic tone mapping with the exact TV menu path and PS5 / Xbox / Windows calibration steps. **Check HGiG on my TV** measures 10 HDR levels and reports whether the TV is really in HGiG (accurate tracking + hard clip), tone mapping, or boosted, plus the clip point to use as the console's max luminance. Samsung note: firmware 2106 removed “Game HDR” (HGiG) from some 2024 models; 2025 models regained it in firmware 1131 as “HDR10 Game: Basic”.

**Xbox Series X (HDR Game):** calibrate the TV's HDR Game mode first (HGiG where offered: LG *Dynamic Tone Mapping → HGiG*; Samsung *Game Mode → HGiG* if your firmware has it), then run *Calibrate HDR for games* and set max luminance where the pattern just disappears – Nitpick's HDR levels step reports that clip point. Game-mode checklists flag every setting that affects input lag (ALLM, Game Motion Plus, LG *Prevent Input Delay → Boost*, VRR…).

**Settings are per input.** Calibrate on the HDMI port your source uses, or use *Apply Picture Settings → All Sources* (Samsung) / *Apply to all inputs* (LG). The report lists every final value to re-enter elsewhere.

### Scores

* **Accuracy (0–100), before → after** – grayscale ΔE (avg & worst), color ΔE, gamma/EOTF tracking.
* **Panel quality / "panel lottery" (0–100)** – things calibration can't fix: uniformity (only if you ran the uniformity step), how small errors can get after calibration, gray-tracking smoothness, near-black tint, HDR gamut coverage (P3, measured in u′v′), contrast. Compared with a *typical calibrated panel of the same technology* (WOLED, QD-OLED, mini-LED, QD-LCD, LCD) → *better than / about / below typical*. The class references are rough, documented expectations in `nitpick/scoring.py` – not lab data for your model. Add a `"reference"` block to a TV profile to compare against published numbers for your exact model.

### TV database

Profiles live in `nitpick/tvdb/*.json` (schema: `nitpick/tvdb/schema.json`); your own go in `~/Library/Application Support/Nitpick/tvdb/`. Included: Samsung 2019, Samsung QLED/Neo QLED 2020–2026, LG OLED 2020, LG OLED 2021–2026. Every fact carries a confidence; low-confidence items show *verify on your set*.

Only Samsung and LG are supported for now. The profile format is described in `schema.json` if you want to adjust a profile for your own set.

Families expand into concrete controls: `wb2` → `wb2.r_gain` "Red Gain" etc.; `wbmp` → `wbmp.50.r`; `cms_rgb` → `cms.red.g`; `cms_lch` → `cms.red.sat`. `year_overrides` patch a profile for specific years (`null` removes a control).

### Adjustment math (pseudocode)

```text
measure patch → XYZ (cd/m²)
rgb = M⁻¹(target primaries, D65) · XYZ              # linear RGB in the target space
balance features   f = ln(rgb[others] / rgb[anchor])  # 0 when neutral; anchor = held channel
luminance feature  f_Y = ln(Y / Y_target(stimulus))   # for gamma/EOTF tracking
J = prior per-click effects from the TV profile       # e.g. Gain step ≈ 0.8 % linear at 80 %
loop:
    observe(f, u):  if controls moved since last time:
                       efficacy = (Δf·JΔu)/|JΔu|²       # <0.25 → channel saturated → switch anchor
                       if efficacy < −0.5 → control works backwards → flip its sign
                       J += (Δf − JΔu)Δuᵀ / |Δu|²        # Broyden update (learn this TV)
                       clamp J to physical bounds (sign kept, 0.15–6× prior)
    Δu* = argmin ‖f + JΔu‖² + λ‖diag(|J|)Δu‖²         # damped least squares
    Δu  = integer search around round(Δu*), clamped to control ranges
    predict f' = f + JΔu → XYZ' → ΔE00'                # shown as "predicted after changes"
    user applies Δu, re-tests → predicted vs actual recorded
```

Colorimetry (ΔE2000, Lab, CCT, locus ΔE, ICtCp/ΔITP, PQ) comes from DisplayCAL's `colormath` and is checked in `tests/` against the published Sharma CIEDE2000 data, ITU reference values and an independent implementation.

### Layout

```
nitpick/
  app.py            entry point (AppKit main loop + local web server)
  mcp.py            MCP server (stdio) that drives the open app: `Nitpick --mcp`
  lgtv.py           LG network control (bscpylgtv): read, set and restore picture settings
  library.py        My TVs: saved calibrations per named TV, re-check reminders
  log.py            logging: Nitpick.log, verbose switch, recent lines for diagnostics and MCP
  desktop.py        native window (WKWebView), menus, keep-awake, sound/Dock alerts, --selftest
  server.py         JSON API + UI (127.0.0.1:8765, secret-token protected)
  workflow.py       session, steps, accuracy profiles, measurement policy, re-test loop
  guidance.py       solver (Jacobian priors, Broyden learning, integer moves)
  colormath.py      unit-explicit facade over vendor/displaycal_colormath.py (DisplayCAL, trimmed to what is used)
  targets.py        SDR/HDR10/HLG/DV targets, patches
  scoring.py        accuracy & panel-lottery scores
  meter.py          ArgyllCMS spotread (persistent pty session, one-shot), simulator
  patterns/macos.py full-screen AppKit/Metal pattern window, display & video-LUT checks
  patterns/pgenerator.py  Raspberry Pi PGenerator client (DV/HDR10/HLG)
  patternfiles.py   USB pattern video generator (lossless, exact code values)
  tvdetect.py       EDID → brand / model year → profile
  tvdb/             TV profiles + schema
  report.py         HTML report with SVG charts
macos/              py2app build (setup.py, entry point, icon drawing)
tests/              101 tests incl. closed-loop calibration against a simulated TV
.github/workflows/  the tests run on every push
```

### Status and limits

* **Tested here:** color math, solver, full closed-loop calibration on a simulated TV (SDR, HDR, Samsung and LG styles), the server and UI, report, spotread pty handling and failures (stand-in spotread), LG network control (stand-in TV), PGenerator protocol (stand-in server), pattern-file code values (decoded and compared).
* **First real run:** one SDR calibration of a real LG OLED (meter, pattern window, LG network control).
* **Not yet tested on real hardware:** the Mac HDR path and the automatic HDR switch, the one-run automatic calibration, a real PGenerator, DV/HDR10+ files on a TV, automatic TV detection. The wizard's own checks (meter check, video-LUT check, HDR signal-path check, re-test loop) are designed to expose problems there.
* TV menu data comes from manuals and reviews and differs by firmware. Low-confidence entries are marked; enter the values your TV shows if they differ – the solver learns per-click effects either way.

## Credits and licenses

GPL-3.0-or-later. Includes code from **DisplayCAL** (colormath, EDID parser; GPL-3.0, © Florian Höch and contributors). PGenerator protocol per **pgen_client** (GPL-3.0, quietvoid). Uses **ArgyllCMS** (© Graeme Gill, installed separately) as the meter driver. Dolby Vision is a trademark of Dolby Laboratories; HDR10+ of HDR10+ Technologies, LLC.
