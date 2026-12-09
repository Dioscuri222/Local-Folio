# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir specification for Local-Folio Portable Windows (.exe)."""

import os
import re
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = Path(SPECPATH).resolve()


def _build_win_version_info():
    """Construct Windows PE VersionInfo metadata for Local-Folio.exe."""
    try:
        from PyInstaller.utils.win32.versioninfo import (
            FixedFileInfo,
            StringFileInfo,
            StringStruct,
            StringTable,
            VarFileInfo,
            VarStruct,
            VSVersionInfo,
        )
    except Exception:
        return None

    raw_ver = os.environ.get("LOCAL_FOLIO_VERSION", "1.5.1").strip().lstrip("v")
    nums = [int(x) for x in re.findall(r"\d+", raw_ver)[:4]]
    while len(nums) < 4:
        nums.append(0)
    ver_tuple = tuple(nums[:4])
    ver_str = ".".join(str(x) for x in ver_tuple[:3])

    return VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=ver_tuple,
            prodvers=ver_tuple,
            mask=0x3F,
            flags=0x0,
            OS=0x40004,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "040904B0",
                        [
                            StringStruct("CompanyName", "Local-Folio Contributors"),
                            StringStruct("FileDescription", "Local-Folio — Local Offline PDF, OCR & Markdown Suite"),
                            StringStruct("FileVersion", ver_str),
                            StringStruct("InternalName", "Local-Folio"),
                            StringStruct("OriginalFilename", "Local-Folio.exe"),
                            StringStruct("ProductName", "Local-Folio"),
                            StringStruct("ProductVersion", ver_str),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )


_version_info = _build_win_version_info()

datas = [
    (str(ROOT / "local-folio.html"), "."),
    (str(ROOT / "assets" / "local-folio.ico"), "assets"),
]
for icon_png in sorted((ROOT / "assets").glob("icon-*.png")):
    datas.append((str(icon_png), "assets"))
for vendor_js in sorted((ROOT / "assets" / "vendor").glob("*.js")):
    datas.append((str(vendor_js), "assets/vendor"))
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
    "win32api",
    "win32con",
    "win32gui",
    "win32com",
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "openai",
]

for pkg in (
    "rapidocr_onnxruntime",
    "rapidocr",
    "onnxruntime",
    "markitdown",
    "magika",
    "pdfplumber",
    "pypdfium2",
    "pypdf",
    "pikepdf",
    "pymupdf",
    "PIL",
    "pillow_heif",
    "numpy",
    "pdf2docx",
    "openpyxl",
    "pptx",
):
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
        "datasets",
        "pyarrow",
        "hf_xet",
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
    version=_version_info,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Local-Folio",
)
