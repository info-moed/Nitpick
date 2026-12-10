---
title: Credits & license
nav_order: 9
---

# Credits and license

Nitpick is free software under the [GNU General Public License v3](https://github.com/info-moed/Nitpick/blob/main/LICENSE) (or any later version).

- **DisplayCAL** – Nitpick includes DisplayCAL's `colormath` module and EDID parser (GPL-3.0, © Florian Höch and contributors).
- **ArgyllCMS** (© Graeme Gill) is the meter driver. It is installed separately and not part of Nitpick.
- **PGenerator** control follows the protocol of the GPL-3.0 `pgen_client` project (quietvoid).
- **[bscpylgtv](https://github.com/chros73/bscpylgtv)** (MIT, chros73) talks to LG TVs over the network; it uses **websockets** (BSD) and **sqlitedict** (Apache 2.0). Its documentation of LG's picture settings per model year is where Nitpick's LG setting names and multipoint positions come from.
- **dovi_tool** and **hdr10plus_tool** (quietvoid) are optional, for experimental Dolby Vision and HDR10+ pattern files.
- **Meter corrections:** X-Rite's correction families ship with Calibrite PROFILER. The per-model spectra come from the community pack compiled by ConnecTED for Light Illusion's ColourSpace, with measurements contributed by calibrators including D-Nice (DeWayne Davis). Nitpick doesn't include any of these files; `scripts/import_corrections.py` converts them on your own Mac.

Calibrite, X-Rite, ColourSpace, Calman, Samsung, LG, Dolby Vision and HDR10+ are trademarks of their respective owners. Nitpick isn't affiliated with or endorsed by any of them.
