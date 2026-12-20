"""Build a self-contained Nitpick.app:  scripts/build_app.sh  (runs: python setup.py py2app)

Lives in macos/ so setuptools doesn't pick up pyproject.toml's dependencies, which py2app rejects.
"""
import sys
from pathlib import Path

from setuptools import setup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from nitpick import __version__  # noqa: E402

setup(
    app=["nitpick_main.py"],  # not Nitpick.py: on a case-insensitive disk it would shadow the package
    name="Nitpick",
    options={"py2app": {
        "packages": ["nitpick", "numpy", "bscpylgtv", "websockets"],  # unzipped: ui/, tvdb/ read from disk
        "includes": ["WebKit", "Quartz", "Metal", "sqlitedict"],  # sqlitedict is a single module
        "excludes": ["pytest", "_pytest", "setuptools", "pip", "tkinter"],
        "iconfile": str(ROOT / "build" / "Nitpick.icns"),
        "dist_dir": str(ROOT / "dist"),
        "bdist_base": str(ROOT / "build" / "py2app"),
        "plist": {
            "CFBundleName": "Nitpick",
            "CFBundleDisplayName": "Nitpick",
            "CFBundleIdentifier": "org.nitpick.Nitpick",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "12.0",
            "LSApplicationCategoryType": "public.app-category.utilities",
            "NSHighResolutionCapable": True,
            "NSHumanReadableCopyright": "GPL-3.0-or-later. Includes DisplayCAL code (GPL-3.0).",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},  # UI is served from 127.0.0.1
            # without it macOS never asks, and every LG or PGenerator connection fails with "No route to host"
            "NSLocalNetworkUsageDescription": "Nitpick connects to your LG TV or PGenerator on your home network "
                                              "to read and set picture settings.",
        },
    }},
)
