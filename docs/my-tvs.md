---
title: My TVs
nav_order: 5
---

# My TVs, reminders and LG network control
{: .no_toc }

1. TOC
{:toc}

## Name your TVs

In the first step, give the TV a name – *Den room*, *Kitchen*, *Bedroom*. When you finish a calibration (the final check), Nitpick saves it under that name automatically:

- the date, the accuracy score before and after, and the panel score;
- the **picture mode to select** on the TV for that calibration;
- the final checklist (Reference, Good or Needs work for each area);
- **every TV setting**, with its menu path – the changed ones first;
- the meter correction used, and the full report.

Each TV keeps one saved calibration per mode – SDR Movie, SDR Game, HDR10 Movie, Dolby Vision and so on – so you don't have to remember which settings go with which mode. Open **📺 My TVs** in the toolbar to see them all, rename a TV, or remove it. Picking a saved name in the first step fills in that TV's model, year and panel type.

![My TVs: the saved calibration for each mode, with the picture mode to select and every setting](images/my-tvs.png)

## Quick check when the TV is plugged in

Nitpick recognises a TV it has calibrated before from the identity data the TV sends over HDMI. The start screen then shows it, with **▶ Quick check**: in about two minutes Nitpick measures grays and colors and shows the final checklist, without changing anything on the TV. If an area can be better and the LG is connected over the network, **⚡ Fix automatically** runs only the steps that fix it, then checks again.

## When to re-check

Panels drift – most in their first few hundred hours, and OLEDs more than LCDs. Nitpick shows each TV's status on the first screen and in My TVs:

| Panel | First re-check | After that |
|---|---|---|
| OLED (WOLED, tandem, QD-OLED) | about 3 months after the first calibration | every 6 months |
| LCD (LED, QLED, Neo QLED, QNED) | every 6 months after the first calibration | every year |

Calibrations within a month of the first one (SDR and HDR the same evening, say) count as the first round. These are rules of thumb, not a standard. A re-check is just the final check: **Re-check this mode** in My TVs starts it with the saved settings. If it still passes, nothing needs changing.

## Let Nitpick set your LG TV

On LG TVs Nitpick can change the settings itself over your home network, instead of you pressing the remote – the same way professional calibration software talks to LG TVs. It uses [bscpylgtv](https://github.com/chros73/bscpylgtv), an open-source library for LG's webOS.

1. On the TV, find its IP address (Settings › General › Network).
2. In Nitpick's equipment step, enter it under **Let Nitpick set the TV** and press **Connect to the TV**.
3. The first time, the TV asks whether to allow the connection – choose **Allow** with the remote.

Nitpick then reads the TV's current values (so suggestions start from what the TV really shows) and saves a backup. In each step, **⚡ Set on TV & re-test** sets the suggested values and measures again; **Restore the TV's original settings** puts the backup back. Nitpick reads every value back after setting it and stops with an error if the TV didn't take one. If a change fails partway (the TV dropped off the network), Nitpick reads the TV again, so it keeps showing what the TV really has. Every session saves a backup of its picture mode. Restore uses the oldest backup of the picture mode the TV is showing, which holds what the TV had before Nitpick first changed it, also after Nitpick was quit and opened again. A backup is never written into a different picture mode.

Nitpick keeps the TV's network address under its name in My TVs. Next time you calibrate that TV, it connects by itself; if the router gave the TV a new address, connect once by hand and the new one is kept.

### One run, no clicks

With the TV connected, **⚡ Calibrate automatically** (after the meter check, or at the bottom of the setup step) does every measuring step in one go: it measures, sets the change on the TV, measures again until the step is on target, then runs the final check and saves the result in My TVs. A change that doesn't help is put back: after two in a row, the best values found go back on the TV. Settings that can't be set over the network (Gamma, Color, Tint) are listed for you to change by hand if you like.

With **Then every other mode, one after the other** ticked (the default), there is nothing to press between modes: when a mode is done and saved, a 10-second countdown (with **Stop here**) starts the next one – SDR Movie, SDR Game, HDR10 Movie, HDR10 Game. Nitpick switches the TV to the matching picture mode over the network (an Expert mode is kept for movies) and skips the warm-up after the first mode. For HDR it asks you – with its own sound – to turn on HDR for the TV in System Settings › Displays. You don't press anything in Nitpick: it sees HDR come on, plays a second sound, checks the Mac's HDR signal and carries on. Before the next SDR calibration it asks you to turn HDR off the same way. The mode being calibrated, and the TV's picture mode, show at the top right.

- Changes go to the **picture mode and input on screen**.
- What it sets: 2-point white balance (gains and offsets), multipoint white balance (22 points on 2020, 2021 and 2023–2025 models; 24 points on 2022 and 2026 models), color management (luminance, saturation, hue), OLED Pixel Brightness, Brightness (black level) and Contrast. Gamma is a named choice on LG TVs and stays a manual setting.
- The setting names and multipoint positions come from LG's own picture-settings data, as documented by bscpylgtv for each generation.

{: .warning }
LG's webOS 26 firmware (late 2026, also rolled out to some older models) blocks this: it rejects the shared signing identity LG control tools use to pair ("403 Pairing rejected: blacklisted certificate detected"). Nitpick then pairs without it, which works, but the firmware no longer lets the pairing read or change picture settings. Nitpick says so once, remembers it for that TV, and shows every change for the remote; measuring and guidance work as before.

{: .note }
Samsung TVs have no comparable network interface, so on Samsung you set the values with the remote.
