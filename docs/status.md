---
title: What's tested
nav_order: 7
---

# What's tested, and what isn't
{: .no_toc }

Nitpick is new. This page says plainly what has been checked and what still has to be proven on real hardware.
{: .fs-5 .fw-300 }

1. TOC
{:toc}

## Tested

- **Color math** against published references: the Sharma CIEDE2000 test data, ITU reference values (for example PQ at 100 nits = 0.5081, HLG 75 % at 1000 nits = 203 nits) and an independent implementation.
- **Whole calibrations, closed loop**, against a deliberately mis-calibrated simulated TV, with Samsung and LG control styles, SDR and HDR. Accuracy goes from about 69 to 85–93. The tests include controls that work backwards, a channel that runs out of headroom, top-down multipoint, and the live step when you change the TV before pressing "I set these values".
- **The app bundle**, off-screen, from a copy outside the project with a bare environment: the window renders, menus are wired, the Mac is kept awake while measuring, requests without the launch secret are refused, a demo calibration runs, and nothing is loaded from outside the bundle.
- **Stop, the meter check, resume, the meter-correction choice per panel type and year, the final checklist**, and the MCP server – which in the tests runs a 2-point white balance end to end over MCP.
- **LG network control** against a stand-in TV that keeps settings the way an LG reports them: connect reads the TV's values, **Set on TV** writes exactly the suggested values (single values and multipoint arrays at the right positions for each model year), Restore puts back what the TV had before Nitpick first changed it (also after a restart), a setting the TV ignores is reported as an error, a change that fails partway leaves Nitpick showing the TV's real values, a wrong model year is refused when the session starts, and a backup is never restored into another picture mode. The app bundle includes the LG library and passes a check that it loads.
- **My TVs and re-check reminders**, the **meter-check correction A/B** (with a stand-in `spotread` that closes and reopens like the real one), **diagnostics** (and that they contain no home path or account name), and that **a failure stops the step, saves diagnostics and lands in the log**. A single misread is read again (up to three times) instead of ending a sweep; a bright patch that reads no light at all gives a clear message; every TV profile, year, mode and accuracy level starts; a continued session keeps its panel type, meter correction and TV name; Demo Mode's TVs and sessions stay apart from real ones.
- **Plumbing:** spotread session handling (with a stand-in spotread), the PGenerator protocol (with a stand-in server), USB pattern code values (decoded and compared), and the meter-correction converter (ArgyllCMS's own installer reads every converted file).

101 automated tests run in about a minute (`.venv/bin/python -m pytest -q`), here and on GitHub on every push. The README lists [what the checks before 1.0 found and fixed](https://github.com/info-moed/Nitpick#before-10-what-was-checked-and-fixed).

## Not yet tested on real hardware

- **A real meter and TV.** In particular, check that ArgyllCMS lists your meter (`spotread -?`) before a long session.
- **The Mac's pattern window on a TV**, and the Mac's HDR output. The video-LUT check and **Check the Mac's HDR output** button are there to expose problems; if macOS alters HDR levels, use the USB pattern files.
- **Dolby Vision and HDR10+ pattern files** are experimental: their metadata follows the tools' documented formats, but they haven't been played on a TV. Check for the Dolby Vision / HDR10+ badge.
- **PGenerator** on a Raspberry Pi.
- **Automatic TV detection** from the TV's EDID.
- **LG network control on webOS 26 firmware:** LG now blocks apps like Nitpick from picture settings (see My TVs). Network control works on TVs still on older firmware.
- **The one-run automatic calibration and the automatic HDR switch on a real TV.** Both are tested against the stand-in TV (including a control that does nothing, which must be put back). LG network control itself has now set a real LG OLED: white balance, multipoint and color management.

## Known limits

- **TV menu data** comes from manuals and reviews and differs by firmware. Low-confidence entries are marked "verify on your set". Nitpick learns each control's real effect either way.
- **The live step's suggestions** come from the profile's per-click effects. On a TV that reacts much more strongly than the profile assumes, they can swing before settling.
- **Meter corrections** from the community pack are single-TV measurements without a stated license or, in most cases, a named measurer. See [Meter corrections](meter-corrections.md).
- **Panel scores** compare against rough, documented expectations for each panel type, not lab data for your model.
- **Brands:** Samsung and LG only for now.
