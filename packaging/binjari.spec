# PyInstaller spec for Binjari: a windowed app folder on Windows, Binjari.app on macOS.
#
#     uv run --group build pyinstaller --noconfirm packaging/binjari.spec
#
# The result goes to dist/Binjari (Windows) or dist/Binjari.app (macOS); the installers
# are made from it by packaging/windows/binjari.iss and packaging/macos/build_app.sh.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT / "src"))
from binjari import __version__  # noqa: E402

a = Analysis(
    [str(ROOT / "src" / "binjari" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(ROOT / "src" / "binjari" / name), "binjari") for name in ("dashboard.html", "icon.png")],
    hiddenimports=collect_submodules("keyring.backends"),  # keyring finds its backends by entry point
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Binjari",
    console=False,
    icon=str(ROOT / "packaging" / "windows" / "binjari.ico") if sys.platform == "win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Binjari")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Binjari.app",
        icon=str(ROOT / "packaging" / "macos" / "AppIcon.icns"),
        bundle_identifier="io.github.oxeunn.binjari",
        version=__version__,
        info_plist={
            "CFBundleDisplayName": "Binjari",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        },
    )
