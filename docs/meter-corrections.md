---
title: Meter corrections
nav_order: 4
---

# Meter corrections
{: .no_toc }

Why your colorimeter needs one, which one Nitpick applies, and where the data comes from.
{: .fs-5 .fw-300 }

1. TOC
{:toc}

## Why it matters

A colorimeter such as the i1Display sees light through three filters that don't exactly match the human eye. Its factory calibration is right for some light spectra and wrong for others – and every TV technology emits a very different spectrum. Without a correction for your panel type, white alone can be off by 1–3 ΔE, and no amount of measuring time fixes that. A **correction** (`.ccss` in ArgyllCMS) holds the spectrum of a panel, measured with a reference spectroradiometer; ArgyllCMS uses it to compute the right filter weighting for your meter.

## Panel types

In Nitpick you pick your TV, its model year and its **panel type**:

| Brand | Panel types |
|---|---|
| Samsung | QD-OLED (S95, and S90/S85 in QD-OLED sizes) · OLED with an LG panel (some S90/S85 sizes) · QLED / Neo QLED · LED / Crystal UHD |
| LG | OLED (WOLED) · Tandem OLED (G5, M5, 77" and 83" C6H …) · QNED · LED / NanoCell / UHD |

Nitpick then applies the installed correction measured on the closest TV: same panel type, nearest model year, real-TV measurements before generic families, and – for LCDs, whose backlights differ by maker – the same brand first. It tells you plainly when a correction is only the closest available, or when none is installed for that panel. The panel type also sets how Nitpick treats the panel: OLED anti-dimming inserts, the black-level check, and the panel-score class.

{: .note }
Some Samsung S90 and S85 sizes use LG's WOLED panels, not QD-OLED – for example the 42", 48" and 83" S90D/S90F in the US. Check your exact model before picking the panel type.

## Where the corrections come from

No TV maker, meter maker or ArgyllCMS publishes downloadable corrections for current TVs. Two sources cover them:

1. **Calibrite PROFILER** (free) includes X-Rite's eight generic families – CCFL, white LED, RGB LED, red/green phosphor, wide-gamut CCFL, OLED, plasma and projector. ArgyllCMS's `oeminst` converts and installs them. The OLED family was measured on a panel with red, green, blue and white subpixels, the layout of LG's WOLED, and the white-LED family fits ordinary LED TVs. There is nothing for quantum-dot LCD, QD-OLED or tandem OLED.
2. **The community spectral pack** – "ColorChecker-i1D3 Spectral CVS Files", compiled by forum member ConnecTED in Light Illusion's thread [Correlation Files for Calibrite/Xrite Colorimeters](https://lightillusion.com/forums/new-software-releases-18/correlation-files-for-calibrite-xrite-colorimeters-1043.html). It holds spectra of about 200 displays measured with reference instruments (Colorimetry Research CR-250/CR-300, JETI 1501/1511, Konica Minolta CS-1000). It covers Samsung QD-OLED from the 2022 S95B to the 2026 S95H, Samsung QLED and Neo QLED from 2019 to 2025, LG OLED from the CX onward, LG's tandem panels (G5, the G6 sizes and a **77C6H**), and LG QNED and NanoCell sets.

`scripts/import_corrections.py` converts the files Nitpick uses from that pack – one per panel type and model year – into ArgyllCMS `.ccss` files with the model year, panel type and measuring instrument in their headers, installs them with `oeminst`, and keeps a few extra measurements in a separate cross-check folder.

{: .warning }
The pack states no license, and most files don't name who measured them. Nitpick never ships the files; download the pack yourself for your own use. Treat each file as a careful measurement of one TV, not a certified reference. Light Illusion itself notes that a reliable spectrometer measurement of your own TV beats any downloaded correction.

## Tandem OLED is its own class

LG's "Primary RGB Tandem" panels (2025 G5 and M5 in most sizes, 2026 G6, and the 77" and 83" C6, sold as C6H) emit a different spectrum from earlier LG OLEDs. Comparing the spectra in the pack:

- **Classic WOLED** white is a blue peak plus one broad yellow-green hump around 555 nm.
- **Tandem** white has separate green (~533 nm) and red (~626 nm) peaks.
- The tandem measurements agree closely with each other and differ a lot from the C4/C5 files.

So a correction made on an older LG OLED applies the wrong weighting to a tandem panel. How far that moves an i1Display's reading has not been published; you can see it on your own meter by reading the same white patch with two corrections:

```bash
spotread -X "$HOME/Library/Application Support/ArgyllCMS/<tandem file>.ccss"
spotread -X "$HOME/Library/Application Support/Nitpick/corrections-crosscheck/<classic C5 file>.ccss"
```

## LG QNED

LG's QNED name covers different backlights. The only QNED measured in the pack (a QNED80) has the narrow red line of a KSF-phosphor LED, not a quantum-dot spectrum. Nitpick applies it for LG QNED, but no true quantum-dot QNED correction is available.

## Best of all: your own

If you have access to a spectrophotometer (an i1Pro, for example), ArgyllCMS's `ccxxmake` can make a correction for your meter on your own TV. Add it under **Use a different file instead** in the equipment step, or put the `.ccss`/`.ccmx` in `~/Library/Application Support/ArgyllCMS` – Nitpick picks it up automatically if its name says which panel type it is for.
