---
title: How it works (write-up)
nav_order: 3
---

# How Nitpick works
{: .no_toc }

A write-up of the approach: what is measured, how a reading becomes "press right 5 times", and how Nitpick decides you are done.
{: .fs-5 .fw-300 }

1. TOC
{:toc}

## The idea

Professional TV calibration usually ends in a 3D LUT loaded into the TV or a video processor. That is precise, but it only works in the picture modes that accept a LUT, never in low-lag Game modes, and it needs software and hardware most people don't have.

Nitpick takes the other route: **everything is done with the TV's own menus** – brightness, 2-point and 20/22-point white balance, the gamma or ST 2084 slider, and the color management system. A calibrator does this by hand in a loop: measure, change a control, measure again. Nitpick runs that loop for you. It knows where each control lives on your Samsung or LG TV, predicts how much one press changes the picture, and turns each measurement into concrete moves.

## From pattern to reading

- **Patterns.** On SDR, the Mac draws each patch full-screen on the TV in the display's own color space, so macOS's color management passes the code values through unchanged. Nitpick checks that the Mac's video lookup table is linear (a calibration curve left loaded for the TV would silently change every patch). HDR10 can come from the Mac's HDR output or, for exact code values, from lossless pattern videos played by the TV's own media player. Dolby Vision and HLG come from a Raspberry Pi running PGenerator, which Nitpick controls over the network.
- **Window size.** An 18 % window for SDR and 10 % for HDR keeps local dimming and OLED brightness limiting from skewing readings. OLED profiles insert a 25 % gray full-screen pattern every ~45 seconds, as professional OLED workflows do.
- **Readings.** Nitpick keeps one ArgyllCMS `spotread` process running on a pseudo-terminal for fast repeated readings, averages 1 to 9 reads per patch depending on the accuracy profile (with a trimmed mean from five reads up), and applies the meter correction for your panel type.

## Turning a reading into moves

Every adjustable step reduces to the same shape: a few **features** that are zero when the picture is on target, a few **controls** the TV offers, and a model of how one press of each control moves each feature.

```text
measure patch → XYZ (cd/m²)
rgb = M⁻¹ · XYZ                         (linear RGB in the target color space, D65 white)
features f = ln(rgb[other] / rgb[held])  (+ ln(Y / Y_target) where brightness also matters)
J = effect of one press of each control on each feature
next move = argmin ‖f + J·Δu‖² + λ‖diag|J| Δu‖²   → rounded, searched locally, clamped to control ranges
prediction  f' = f + J·Δu → XYZ' → ΔE2000'      (shown as "expected after changes")
```

- **Starting effects** (`J`) come from the TV profile: how much one press of Red Gain moves red at 80 % gray, how much one step of the gamma slider moves the brightness curve, and so on. They are rough by design.
- **Learning.** After you make the changes and re-test, Nitpick compares the change it expected with the one it measured and corrects `J` (a Broyden update). If a control did almost nothing, its channel has hit a limit and Nitpick holds that channel instead. If a control works backwards, its sign is flipped. Learned effects stay within physical bounds, so one noisy reading can't throw the model off. Two or three rounds are usually enough for Nitpick to know your particular TV.
- **Damping.** The step is regularized per control, so a big error doesn't produce a wild move, and a small one doesn't stall at ±1.

### Which color to hold

White balance has three channels but only two independent color errors, so one channel is held and the others move. At **maximum brightness** Nitpick holds green, which carries about 72 % of the light, and moves red and blue. If a channel runs out of headroom – still short at its maximum gain – Nitpick detects it and holds that channel instead, lowering the others. That is the only way to reach D65 at full brightness. With a **brightness target** (say 200 nits) it holds the weakest channel and lowers the others, so nothing clips.

### Steps in order

| Step | What it fixes | Passes at |
|---|---|---|
| Brightness & white (live) | Light output and a neutral white, with live RGB bars while you press buttons | white ΔE ≤ 1, brightness ±3 % |
| Black & white levels | Crushed or lifted near-black, clipping and per-channel clipping near white, HDMI range mismatch; HDR peak and clip point | every step distinct |
| White balance (2-point) | Offsets for the dark end and gains for the bright end, solved together | grayscale ΔE ≤ 1.5 |
| Gamma / EOTF | The brightness curve with the global gamma or ST 2084 slider | within 0.10 gamma / ±10 % |
| Multipoint white balance | Each 10/20/22-point control, **top-down from 100 %** because 100 % defines white; skipped points are interpolated | ΔE ≤ 1.5 per point |
| Color management | 75 % primaries and secondaries with Samsung's per-color R/G/B or LG's luminance/saturation/tint | ΔE ≤ 2 (SDR), 3 (HDR) |

The live step is the one exception to learning: its readings keep arriving while you are still pressing the remote, before you report the new values, so a change can't be paired with the values that caused it. It suggests from the profile's per-click effects; every later step learns.

## Scores and the finish line

- **Accuracy score (0–100), before → after**, from grayscale error (average and worst), color error and brightness-curve tracking.
- **Panel quality (0–100)** – what calibration can't fix: uniformity (if you ran that step, which weighs the most), how small the errors got, how smooth the gray ramp is, near-black tint, contrast and, in HDR, color range. It is compared with a typical calibrated panel of the same type and reported as *better than*, *about* or *below* typical. Those references are documented rough expectations, not lab data for your model.
- **Final checklist.** Grays, the brightness curve, colors and white level each get *Reference*, *Good* or *Needs work*, with the worst spot ("95 % gray: ΔE 5.6, not enough blue") and a button to the exact step and point that fixes it. The limits are reasonable cut-offs, not an official standard: grays are Reference at ΔE ≤ 1, gamma within 0.05, colors at ΔE ≤ 2 in SDR.
- **Report.** A printable page with the scores, before/after charts, the color map, every final TV setting with its menu path, and the history of each change with predicted against measured results.

## Accuracy profiles

| Profile | Typical time | Adds |
|---|---|---|
| Quick | ~5 min | baseline, live adjustment, 2-point, gamma, 1 read per patch |
| Standard | ~25 min | levels, multipoint (every other point), CMS, 2 reads |
| Thorough | ~1 h | 15-minute warm-up, 5 % gray steps, ColorChecker, drift tracking, 3 reads |
| Reference | ~2 h | 30-minute warm-up, 2.5 % steps, saturation sweeps, 7 reads |
| Supreme | up to 8 h | 45-minute warm-up, a 729-patch RGB cube, 9 reads, drift correction every 8 patches |

Times are recomputed from your meter's real reading speed. Past about an hour, the meter correction and the panel's own stability limit accuracy more than extra readings do.

## Setting the TV over the network (LG)

On LG TVs the loop can run without the remote: Nitpick reads the TV's current values when it connects (so its model starts from what the TV really shows), writes each suggestion through LG's picture-settings interface, and measures again. Multipoint white balance is an array per channel; Nitpick changes only the points it means to and keeps the rest as the TV had them. A backup of every value it may touch is saved first. Details: [My TVs](my-tvs.md#let-nitpick-set-your-lg-tv).

## Privacy and safety

The window talks to Nitpick's engine through a server on `127.0.0.1` only, and every request needs a secret the app creates at launch – web pages in your browser can't control it. Nothing listens on the network. Sessions, reports and autosaves stay in `~/Library/Application Support/Nitpick`.
