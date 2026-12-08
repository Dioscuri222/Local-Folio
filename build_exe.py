"""Build Windows Local-Folio.exe (--onedir) in Portable (.zip) and/or Installer (Setup.exe) modes."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / "dist"
APP_OUT_DIR = DIST_DIR / "Local-Folio"
ZIP_OUT_PATH = DIST_DIR / "Local-Folio-Windows-x64-Portable.zip"
PATCH_OUT_PATH = DIST_DIR / "Local-Folio-Windows-x64-AppPatch.zip"
DEPS_HASH_OUT_PATH = DIST_DIR / "deps_hash.txt"
SETUP_OUT_PATH = DIST_DIR / "Local-Folio-Windows-x64-Setup.exe"
SHA_OUT_PATH = DIST_DIR / "SHA256SUMS.txt"
ISS_PATH = ROOT / "packaging" / "windows" / "local_folio.iss"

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
- pillow-heif / libheif (BSD-3-Clause / LGPL-3.0 License)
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


def find_iscc() -> Optional[Path]:
    env_path = os.environ.get("ISCC_PATH")
    candidates: List[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    which_iscc = shutil.which("ISCC") or shutil.which("iscc")
    if which_iscc:
        candidates.append(Path(which_iscc))
    candidates.extend(
        [
            Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
            Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        ]
    )
    for c in candidates:
        if c and c.is_file():
            return c
    return None


def compute_deps_hash() -> str:
    req_path = ROOT / "requirements.txt"
    if not req_path.is_file():
        return ""
    norm = req_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def build_pyinstaller(version: str = "1.3.0") -> Path:
    icon_path = ROOT / "assets" / "local-folio.ico"
    if not icon_path.exists():
        print("Generating brand icon...")
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_icon.py")], check=True)

    print(f"Running PyInstaller (--onedir, version {version})...")
    env = os.environ.copy()
    env["LOCAL_FOLIO_VERSION"] = version
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "local_folio.spec")],
        cwd=str(ROOT),
        env=env,
        check=True,
    )

    exe_path = APP_OUT_DIR / "Local-Folio.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"Expected executable not found: {exe_path}")

    shutil.copy2(ROOT / "README.md", APP_OUT_DIR / "README.md")
    (APP_OUT_DIR / "THIRD_PARTY_NOTICES.txt").write_text(THIRD_PARTY_NOTICES, encoding="utf-8")
    (APP_OUT_DIR / "app_version.txt").write_text(f"{version}\n", encoding="utf-8")
    deps_hash = compute_deps_hash()
    if deps_hash:
        (APP_OUT_DIR / "deps_hash.txt").write_text(f"{deps_hash}\n", encoding="utf-8")
        DEPS_HASH_OUT_PATH.write_text(f"{deps_hash}\n", encoding="utf-8")
    return exe_path


def package_app_patch() -> Path:
    """Create a lightweight App-Core Patch ZIP (skips heavy native engines like cv2/onnxruntime/pymupdf)."""
    if PATCH_OUT_PATH.exists():
        PATCH_OUT_PATH.unlink()
    root_allow = {
        "Local-Folio.exe",
        "app_version.txt",
        "deps_hash.txt",
        "README.md",
        "THIRD_PARTY_NOTICES.txt",
    }
    internal_dir = APP_OUT_DIR / "_internal"
    print(f"Packaging {PATCH_OUT_PATH.name} (app-core delta patch)...")
    with zipfile.ZipFile(PATCH_OUT_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fname in sorted(root_allow):
            fp = APP_OUT_DIR / fname
            if fp.is_file():
                zf.write(fp, (Path("Local-Folio") / fname).as_posix())
        if internal_dir.is_dir():
            for rel_name in ("local-folio.html", "base_library.zip"):
                fp = internal_dir / rel_name
                if fp.is_file():
                    zf.write(fp, (Path("Local-Folio") / "_internal" / rel_name).as_posix())
            assets_dir = internal_dir / "assets"
            if assets_dir.is_dir():
                for item in sorted(assets_dir.rglob("*")):
                    if item.is_file():
                        arc = Path("Local-Folio") / item.relative_to(APP_OUT_DIR)
                        zf.write(item, arc.as_posix())
    return PATCH_OUT_PATH


def package_portable() -> Path:
    portable_marker = APP_OUT_DIR / "portable.txt"
    portable_marker.write_text(
        "Portable mode marker: logs and runtime data stay inside this folder.\n",
        encoding="utf-8",
    )
    if ZIP_OUT_PATH.exists():
        ZIP_OUT_PATH.unlink()
    print(f"Packaging {ZIP_OUT_PATH.name}...")
    with zipfile.ZipFile(ZIP_OUT_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(APP_OUT_DIR.rglob("*")):
            if item.is_file():
                arcname = Path("Local-Folio") / item.relative_to(APP_OUT_DIR)
                zf.write(item, arcname.as_posix())
    return ZIP_OUT_PATH


def package_installer(iscc_path: Path, version: str) -> Path:
    if not ISS_PATH.is_file():
        raise FileNotFoundError(f"Inno Setup script not found: {ISS_PATH}")
    if SETUP_OUT_PATH.exists():
        SETUP_OUT_PATH.unlink()
    print(f"Building installer {SETUP_OUT_PATH.name} with {iscc_path}...")
    subprocess.run(
        [str(iscc_path), f"/DAppVersion={version}", str(ISS_PATH)],
        cwd=str(ROOT),
        check=True,
    )
    if not SETUP_OUT_PATH.is_file():
        raise FileNotFoundError(f"Expected installer not found: {SETUP_OUT_PATH}")
    return SETUP_OUT_PATH


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Local-Folio Windows Portable & Installer packages.")
    parser.add_argument(
        "--mode",
        choices=["portable", "installer", "all"],
        default="all",
        help="Build target: portable (.zip), installer (Setup.exe), or all (default).",
    )
    parser.add_argument("--version", default="1.4.0", help="AppVersion passed to PyInstaller and Inno Setup.")
    args = parser.parse_args()

    exe_path = build_pyinstaller(version=args.version)
    checksum_lines: List[str] = [f"{sha256_file(exe_path)}  Local-Folio/Local-Folio.exe"]

    patch_path = package_app_patch()
    checksum_lines.append(f"{sha256_file(patch_path)}  {patch_path.name}")
    if DEPS_HASH_OUT_PATH.is_file():
        checksum_lines.append(f"{sha256_file(DEPS_HASH_OUT_PATH)}  {DEPS_HASH_OUT_PATH.name}")

    if args.mode in ("portable", "all"):
        zip_path = package_portable()
        checksum_lines.append(f"{sha256_file(zip_path)}  {zip_path.name}")

    if args.mode in ("installer", "all"):
        iscc = find_iscc()
        if iscc is None:
            if args.mode == "installer":
                raise FileNotFoundError("Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 or pass --mode portable.")
            print("[WARN] Inno Setup 6 (ISCC.exe) not found; skipping installer build.")
        else:
            setup_path = package_installer(iscc, version=args.version)
            checksum_lines.append(f"{sha256_file(setup_path)}  {setup_path.name}")

    SHA_OUT_PATH.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")
    print("\nBuild complete:")
    for line in checksum_lines:
        print(f"  {line}")
    print(f"  SUMS: {SHA_OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
