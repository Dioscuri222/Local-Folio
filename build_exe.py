"""Build portable Windows standalone Local-Folio.exe (--onedir) and zip archive."""

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / "dist"
APP_OUT_DIR = DIST_DIR / "Local-Folio"
ZIP_OUT_PATH = DIST_DIR / "Local-Folio-Windows-x64.zip"
SHA_OUT_PATH = DIST_DIR / "SHA256SUMS.txt"

THIRD_PARTY_NOTICES = """Local-Folio — Third-Party Open-Source Notices
=================================================

Local-Folio bundles the following open-source components:

- FastAPI (MIT License)
- Uvicorn (BSD-3-Clause License)
- Microsoft MarkItDown (MIT License)
- RapidOCR / rapidocr_onnxruntime (Apache-2.0 License)
- PyMuPDF (AGPL-3.0 License — source code: https://github.com/Dioscuri222/Local-Folio)
- pdf2docx (GPL-3.0 License)
- pypdf (BSD-3-Clause License)
- pypdfium2 (Apache-2.0 / BSD-3-Clause License)
- pikepdf (MPL-2.0 License)
- Pillow (HPND License)
- openpyxl (MIT License)
- python-pptx (MIT License)
- Lucide Icons (ISC License)
- DOMPurify (Apache-2.0 / MPL-2.0 License)
- Marked (MIT License)
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    icon_path = ROOT / "assets" / "local-folio.ico"
    if not icon_path.exists():
        print("Generating brand icon...")
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_icon.py")], check=True)

    print("Running PyInstaller (--onedir)...")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "local_folio.spec")],
        cwd=str(ROOT),
        check=True,
    )

    exe_path = APP_OUT_DIR / "Local-Folio.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"Expected executable not found: {exe_path}")

    # Copy documentation, third-party notices, and portable marker
    shutil.copy2(ROOT / "README.md", APP_OUT_DIR / "README.md")
    (APP_OUT_DIR / "THIRD_PARTY_NOTICES.txt").write_text(THIRD_PARTY_NOTICES, encoding="utf-8")
    (APP_OUT_DIR / "portable.txt").write_text("", encoding="utf-8")

    # Package portable zip archive
    if ZIP_OUT_PATH.exists():
        ZIP_OUT_PATH.unlink()
    print(f"Packaging {ZIP_OUT_PATH.name}...")
    with zipfile.ZipFile(ZIP_OUT_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(APP_OUT_DIR.rglob("*")):
            if item.is_file():
                arcname = Path("Local-Folio") / item.relative_to(APP_OUT_DIR)
                zf.write(item, arcname.as_posix())

    exe_sha = sha256_file(exe_path)
    zip_sha = sha256_file(ZIP_OUT_PATH)
    SHA_OUT_PATH.write_text(
        f"{exe_sha}  Local-Folio/Local-Folio.exe\n{zip_sha}  Local-Folio-Windows-x64.zip\n",
        encoding="utf-8",
    )

    print(f"Build complete:")
    print(f"  EXE : {exe_path} ({exe_path.stat().st_size:,} bytes) sha256={exe_sha}")
    print(f"  ZIP : {ZIP_OUT_PATH} ({ZIP_OUT_PATH.stat().st_size:,} bytes) sha256={zip_sha}")
    print(f"  SUMS: {SHA_OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
