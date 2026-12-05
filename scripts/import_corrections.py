"""Turn the community "ColorChecker-i1D3 Spectral CVS Files" pack into ArgyllCMS .ccss corrections
for the Samsung and LG panel types Nitpick knows, and install them with ArgyllCMS's oeminst.

    python3 scripts/import_corrections.py ~/Downloads/NitpickCorrections/pack

The pack (Light Illusion forum, compiled by ConnecTED; no license stated) is spectral data measured on
real TVs with reference spectroradiometers: 401 values per row, 380–780 nm in 1 nm steps, one row per
primary/white. It is used here on your own Mac only – Nitpick never ships it.

Each picked file gets its TV's model year in DISPLAY and a TECHNOLOGY that Nitpick's correction_kind()
maps to a panel type, so Nitpick applies the right one for the panel type and year you choose.
Cross-check files go to ~/Library/Application Support/Nitpick/corrections-crosscheck (never auto-applied).
"""
from __future__ import annotations

import csv
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TANDEM, WOLED, QDOLED = "WOLED Primary RGB Tandem", "WRGB OLED (WOLED)", "QD-OLED"
QDLCD, QNED, WLED = "Quantum dot LCD", "LG QNED (KSF phosphor LED)", "White LED LCD"

# (pack file name without " - <instrument>.csv", DISPLAY to write, TECHNOLOGY)
PICK = [
    ("LG 77C6H (Primary RGB Tandem WRGB OLED 2.0)", "LG 77C6H (2026)", TANDEM),
    ("LG G5 (WRGB OLED)", "LG G5 (2025)", TANDEM),  # labelled WRGB, but its spectrum is the tandem one
    ("LG B6 (WRGB OLED)", "LG B6 (2026)", WOLED),
    ("LG C5 (WRGB OLED)", "LG C5 (2025)", WOLED),
    ("LG C4 (WRGB OLED)", "LG C4 (2024)", WOLED),
    ("LG C3 (WRGB OLED)", "LG C3 (2023)", WOLED),
    ("LG C2 (WRGB OLED)", "LG C2 (2022)", WOLED),
    ("LG C1 (WRGB OLED)", "LG C1 (2021)", WOLED),
    ("LG CX (WRGB OLED)", "LG CX (2020)", WOLED),
    ("LG QNED80 (IPS LED)", "LG QNED80", QNED),
    ("LG NANO86 (IPS Full Array LED)", "LG NANO86 (2020)", WLED),
    ("Samsung 77S95H (RGB QD-OLED Penta Tandem)", "Samsung 77S95H (2026)", QDOLED),
    ("Samsung S95F (RGB QD-OLED)", "Samsung S95F (2025)", QDOLED),
    ("Samsung S95D (RGB QD-OLED)", "Samsung S95D (2024)", QDOLED),
    ("Samsung S95C (RGB QD-OLED)", "Samsung S95C (2023)", QDOLED),
    ("Samsung S95B (RGB QD-OLED)", "Samsung S95B (2022)", QDOLED),
    ("Samsung 77S90FAE (WRGB OLED)", "Samsung 77S90F with LG panel (2025)", WOLED),
    ("Samsung QN90F (VA Mini QD-LED)", "Samsung QN90F (2025)", QDLCD),
    ("Samsung QN90D (IPS-ADS QD-Mini LED)", "Samsung QN90D (2024)", QDLCD),
    ("Samsung QN90B (VA Mini QD-LED)", "Samsung QN90B (2022)", QDLCD),
    ("Samsung QN90A (IPS Mini QD-LED)", "Samsung QN90A (2021)", QDLCD),
    ("Samsung Q90T (VA Direct QD-LED)", "Samsung Q90T (2020)", QDLCD),
    ("Samsung Q90R (VA QD-LED)", "Samsung Q90R (2019)", QDLCD),
    ("Samsung DU7200 (VA Edge-LED)", "Samsung DU7200 (2024)", WLED),
]
CROSSCHECK = [  # other measurements of tandem panels, to compare against with spotread -X
    ("LG 83G6 (WRGB OLED)", "LG 83G6 (2026)", TANDEM),
    ("LG 65G6 (WRGB OLED)", "LG 65G6 (2026)", TANDEM),
    ("Samsung 65S95H (RGB QD-OLED Penta Tandem)", "Samsung 65S95H (2026)", QDOLED),
    ("LG C5 (WRGB OLED)", "LG C5 (2025) classic WOLED", WOLED),  # tandem-vs-classic comparison
]
ORIGIN = "Light Illusion community pack (ConnecTED), 24 Nov 2026"


def find(pack: Path, stem: str) -> Path:
    hits = [p for p in pack.glob("*.csv") if p.name.startswith(stem + " - ")]
    if len(hits) != 1:
        raise SystemExit(f"expected one file for {stem!r} in {pack}, found {len(hits)}")
    return hits[0]


def to_ccss(src: Path, display: str, tech: str) -> str:
    rows = [[float(v) for v in r] for r in csv.reader(src.open(encoding="utf-8-sig")) if r]
    assert len(rows) >= 3 and all(len(r) == 401 for r in rows), f"{src.name}: not 401-band spectra"
    # small negatives are spectrometer baseline noise (e.g. the S95C red tail near 780 nm, where neither the
    # eye nor the meter's filters respond): set them to 0 as X-Rite's own files do; refuse anything bigger
    assert all(-min(r) <= 0.05 * max(r) for r in rows), f"{src.name}: large negative values – bad data?"
    rows = [[max(v, 0.0) for v in r] for r in rows]
    instrument = src.stem.split(" - ", 1)[1]
    head = [
        "CCSS   ", "", f'ORIGINATOR "{ORIGIN}"', f'CREATED "{time.ctime()}"', f'DISPLAY "{display}"',
        f'TECHNOLOGY "{tech}"', 'DISPLAY_TYPE_REFRESH "NO"', f'REFERENCE "{instrument}"',
        'SPECTRAL_BANDS "401"', 'SPECTRAL_START_NM "380.000000"', 'SPECTRAL_END_NM "780.000000"',
        'SPECTRAL_NORM "1.000000"', f'DESCRIPTOR "{src.name}"', "",
        "NUMBER_OF_FIELDS 402", "BEGIN_DATA_FORMAT",
        "SAMPLE_ID " + " ".join(f"SPEC_{nm}" for nm in range(380, 781)), "END_DATA_FORMAT", "",
        f"NUMBER_OF_SETS {len(rows)}", "BEGIN_DATA",
    ]
    data = [f"{i} " + " ".join(f"{v:.6g}" for v in r) for i, r in enumerate(rows, 1)]
    return "\n".join(head + data + ["END_DATA", ""])


def safe_name(display: str, tech: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in f"{display} {tech}").strip("_") + ".ccss"


def main(pack: str):
    pack = Path(pack).expanduser()
    with tempfile.TemporaryDirectory() as td:
        files = []
        for stem, display, tech in PICK:
            out = Path(td) / safe_name(display, tech)
            out.write_text(to_ccss(find(pack, stem), display, tech), encoding="utf-8")
            files.append(str(out))
        # oeminst parses each file (so a broken one fails here) and copies it to ArgyllCMS's user folder
        subprocess.run(["oeminst", "-v", *files], check=True)
    cross = Path.home() / "Library/Application Support/Nitpick/corrections-crosscheck"
    cross.mkdir(parents=True, exist_ok=True)
    for stem, display, tech in CROSSCHECK:
        (cross / safe_name(display, tech)).write_text(to_ccss(find(pack, stem), display, tech), encoding="utf-8")
    print(f"Installed {len(PICK)} corrections; {len(CROSSCHECK)} cross-check files in {cross}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/Downloads/NitpickCorrections/pack"))
