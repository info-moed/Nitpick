---
title: Home
nav_order: 1
---

# Nitpick

**Guided TV calibration for Samsung and LG TVs, on a Mac.** Your Mac shows test patterns on the TV, a colorimeter measures them, and Nitpick tells you exactly which setting to change in the TV's own menus, by how much, and which button to press. It measures again, and repeats until each part of the picture is within tolerance.
{: .fs-5 .fw-300 }

[Get started](getting-started.md){: .btn .btn-primary .mr-2 } [Read the write-up](how-it-works.md){: .btn .mr-2 } [Source on GitHub](https://github.com/info-moed/Nitpick){: .btn }

![The white balance step: each card names the setting, the old and new value, which arrow to press and how many times, and the menu path](images/white-balance.png)

## What it does

- **Exact moves, not vague advice.** Every suggestion is a card such as *IRE 20 · Blue: −2 → +3, press right 5×* with the full menu path (*Advanced Settings › Color › White Balance › 20 Point IRE › IRE 20 › Blue*). Tick it off, press **I made the changes – re-test**, and Nitpick shows what it predicted against what it measured.
- **No 3D LUTs.** Everything is done with the TV's own controls – brightness, 2-point and 20/22-point white balance, gamma or the ST 2084 slider, and the color management system – so it works in every picture mode, including low-lag Game modes.
- **It learns your TV.** After each change, Nitpick compares the effect it expected with the one it measured and corrects its model of how your TV responds, so the next suggestion is closer.
- **A clear finish line.** The final check grades grays, the brightness curve, colors and white level as *Reference*, *Good* or *Needs work*, names the worst spot, and links to the exact step and point that fixes it.
- **The right meter correction, automatically.** Pick your panel type – Samsung QD-OLED, QLED/Neo QLED or LED; LG OLED, tandem OLED, QNED or LED – and Nitpick applies the correction measured on the closest TV for that type and model year. See [Meter corrections](meter-corrections.md).
- **LG TVs: no remote needed.** Connect Nitpick to your LG over your home network and it sets white balance, colors and brightness itself – it reads your TV's current values first, saves them, and can put them back.
- **My TVs.** Name your TVs (Den room, Kitchen, Bedroom …). Every finished calibration is saved under that name with every setting and the picture mode to select, and Nitpick tells you when each TV is due for a re-check. See [My TVs](my-tvs.md).
- **Built for troubleshooting.** Verbose logging, one-click diagnostics, and when something fails Nitpick stops right there and saves the details – readable by an assistant over [MCP](mcp.md).
- **SDR, HDR10, HLG, HDR10+ and Dolby Vision** signal paths, an HGiG and console advisor for HDR gaming, a panel uniformity check, and a printable report with every final TV setting.

![Final check: before and after accuracy scores, panel quality compared with a typical calibrated panel, and the final checklist](images/final-check.png)

## What you need

- A Mac (tested on Apple silicon; Intel is untested) connected to the TV by HDMI as an **extended** display.
- A colorimeter that ArgyllCMS supports – the Calibrite Display Plus HL and the rest of the i1Display family.
- [ArgyllCMS](https://www.argyllcms.com) (free; `brew install argyll-cms`).
- A Samsung (2019–2026) or LG OLED (2020–2026) TV. Other Samsung and LG sets work through the panel-type choice; menu names may differ slightly.

No meter yet? **File › Demo Mode** runs everything against a virtual TV. Demo sessions and demo TVs are kept apart from your real ones.

## Status

Nitpick is new. Its color math is checked against published reference values, and full calibrations are tested end to end against a simulated TV, but it has **not yet been run against a real meter and TV**. Read [What's tested](status.md) before relying on it.
