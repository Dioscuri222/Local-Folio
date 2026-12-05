# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir specification for Local-Folio Portable Windows (.exe)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "local-folio.html"), "."),
    (str(ROOT / "assets" / "local-folio.ico"), "assets"),
]
for icon_png in sorted((ROOT / "assets").glob("icon-*.png")):
    datas.append((str(icon_png), "assets"))
binaries = []
hiddenimports = [
    "local_folio_server",
    "pdf_extended_routes",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "multipart",
    "python_multipart",
]

for pkg in ("rapidocr_onnxruntime", "rapidocr", "onnxruntime", "markitdown", "magika", "pdfplumber", "pypdfium2"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas.extend(pkg_datas)
        binaries.extend(pkg_bins)
        hiddenimports.extend(pkg_hidden)
    except Exception:
        try:
            datas.extend(collect_data_files(pkg))
        except Exception:
            pass

a = Analysis(
    [str(ROOT / "desktop_launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",
        "torchvision",
        "torchaudio",
        "transformers",
        "speech_recognition",
        "pydub",
        "scipy",
        "matplotlib",
        "pytest",
        "playwright",
        "IPython",
        "jupyter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Local-Folio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "local-folio.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Local-Folio",
)
