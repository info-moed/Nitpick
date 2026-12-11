---
title: Getting started
nav_order: 2
---

# Getting started
{: .no_toc }

1. TOC
{:toc}

## Build the app

Nitpick is built from source. You need [Homebrew](https://brew.sh), Python 3.12 or 3.13 and the Xcode command-line tools. So far it has only been built and run on an Apple silicon Mac with macOS 27; Intel Macs and older macOS versions (12 or later should work) are untested.

```bash
git clone https://github.com/info-moed/Nitpick.git
cd Nitpick
scripts/setup_macos.sh     # ArgyllCMS, ffmpeg, optional HDR tools, and a Python environment
scripts/build_app.sh       # builds dist/Nitpick.app and runs its self-test
```

Drag `dist/Nitpick.app` to Applications. An app you built yourself opens normally. The app is self-contained: Python and everything it needs are inside the bundle. ArgyllCMS stays a separate Homebrew install.

You can also run it straight from the source folder: `.venv/bin/python -m nitpick` (add `--simulate` for the virtual TV).

## Check the meter

Plug in the meter, then in Terminal:

```bash
spotread -?
```

The meter should be listed on a numbered port as a USB device. In Nitpick, **Find my meter** does the same check and ignores Bluetooth serial ports that ArgyllCMS also lists. ArgyllCMS supports the i1Display family; its documentation names the Calibrite Display Plus and Pro but not every newer variant, so confirm your meter shows up before a long session.

## Install meter corrections

A colorimeter needs a correction for your TV's panel technology – this matters more for accuracy than anything else. See [Meter corrections](meter-corrections.md) for what to install and why. In short:

- **Calibrite PROFILER** (free from Calibrite) ships eight generic correction families. Import them with ArgyllCMS's `oeminst`, pointing it at the `.edr` files inside the app.
- **Per-model corrections** for Samsung and LG TVs come from a community spectral pack. Download it yourself, unzip it, and run:

  ```bash
  python3 scripts/import_corrections.py ~/Downloads/<unzipped pack folder>
  ```

## Set up the TV and the Mac

- Connect the TV as an **extended** display (System Settings › Displays), at its native resolution and 60 Hz – not mirrored. Nitpick refuses to start a session if it can't find the TV as its own screen.
- Turn Night Shift off, and set the Mac's HDR switch for the TV to match the mode you calibrate (off for SDR).
- Put the meter flat on the middle of the screen and tape the cable so it can't move.
- Let an OLED warm up for 15–30 minutes; the longer accuracy profiles include a warm-up step.

## Your first session

The first screen asks five questions: how familiar you are with calibration, which TV (its name – e.g. *Den room* – family, model year and **panel type**), what to calibrate (SDR, HDR10, Dolby Vision…), how much time you have and the room, and an equipment check. Then:

1. **Prepare the TV** – a checklist of the exact menu paths that turn off processing (motion smoothing, dynamic contrast, energy saving). ⚡ marks settings that affect input lag in Game modes.
2. **Check the meter** – five readings of white and one of black catch a meter off the screen, a cable that moves, or light leaking under it.
3. **Measure the starting point**, then work through the steps. Each one shows the moves; you make them, press **I made the changes – re-test**, and repeat until it passes.
4. **Final check & scores** – the checklist tells you whether you reached reference and where to go if not. Save the report; it lists every final TV setting so you can re-enter them on other inputs.

When you finish, the calibration is saved in [My TVs](my-tvs.md) under the TV's name. On LG TVs you can let Nitpick [set the values itself](my-tvs.md#let-nitpick-set-your-lg-tv) instead of pressing the remote.

Nitpick plays a sound and bounces its Dock icon when it needs you at the TV, keeps the Mac and TV awake while measuring, and autosaves after every step. **Stop** (⌘.) ends a run at any time, and the first screen offers to continue a saved session.

![Choosing the panel type sets the meter correction automatically](images/panel-type.png)
