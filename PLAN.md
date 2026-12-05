# Local-Folio — Master Planning & Roadmap

> Daftar rencana pengembangan **Local-Folio** dengan status implementasi (`[x]` = sudah diimplementasikan, `[ ]` = belum diimplementasikan).

---

## 1. Windows Distribution & Packaging (Branch `windows`)

- [x] **Branch `windows` & pemisahan workflow dari `main`** (`0623362`)
- [x] **Dual Mode Build (`build_exe.py --mode portable|installer|all`)** — menghasilkan `Local-Folio-Windows-x64-Portable.zip`, `Local-Folio-Windows-x64-Setup.exe`, dan `SHA256SUMS.txt`
- [x] **Deteksi Runtime Portable vs Installed (`desktop_launcher.py`)** — cek `portable.txt` untuk mengarahkan log ke `<app_dir>\logs` vs `%LOCALAPPDATA%\Local-Folio\logs`
- [x] **Inno Setup 6 Installer (`packaging/windows/local_folio.iss`)** — Per-User default (`{localappdata}\Programs\Local-Folio`) + shortcut Start Menu/Desktop
- [x] **Opsi Full Uninstall (hapus data `%LOCALAPPDATA%\Local-Folio`)** — dialog konfirmasi di `[Code] CurUninstallStepChanged` + dukungan `/PURGE=1`
- [x] **GitHub Actions Windows CI (`.github/workflows/windows-release.yml`)** — build otomatis di `windows-latest` untuk tag `win-v*` + catatan SmartScreen
- [ ] **Windows Level 2 In-App Auto-Updater ("Update Now"):**
  - [ ] `GET /api/update-check` (cek GitHub Releases `win-v*`, timeout 3s, khusus mode desktop)
  - [ ] `POST /api/apply-update` (unduh `Setup.exe` / `Portable.zip` + verifikasi `SHA256SUMS.txt`)
  - [ ] Eksekusi update tanpa browser (`Setup.exe /SILENT /CLOSEAPPLICATIONS` untuk Installed, script PowerShell `%TEMP%` untuk Portable)
  - [ ] Banner UI *"Update tersedia — Update Now"* di `local-folio.html`
- [ ] **Pemangkasan Ukuran `.exe` (`local_folio.spec` / clean `.venv`):**
  - [ ] Tambahkan `pyarrow`, `hf_xet`, `datasets`, `speech_recognition`, `pydub` ke `excludes` (potensi hemat ~130+ MB)

---

## 2. Akurasi OCR & MarkItDown (`local_folio_server.py` & `local-folio.html`)

- [x] **Preset Mode UI (`Document / Photo` vs `Screenshot / Dark Mode / Code`)** *(sudah ada di working tree, belum di-commit)*
- [x] **Dual-Pass Dark-Mode Screenshot (`_build_screenshot_enhanced_image`)** *(sudah ada di working tree)*
- [x] **Small-Image Upscale (`min height 48px`) + Edge-Color Padding (`24px`)** *(sudah ada di working tree — naikkan akurasi karakter SROIE 41.7% → 69.6%)*
- [x] **Toggle Opsional `Smart Fix (Ollama)` (`_smart_fix_ocr_text`)** *(sudah ada di working tree)*
- [x] **Skrip Audit Otomatis CER/WER (`scripts/audit_ocr.py`)** *(sudah ada di working tree)*
- [x] **Export `.md` di Tab OCR (`local-folio.html`)** — heading per file/halaman + tabel Markdown dari `table_rows`
- [x] **MarkItDown Per-Page OCR Fallback (`local_folio_server.py`)** — OCR otomatis per halaman PDF yang teksnya kosong + toggle **Force OCR** & OCR gambar di DOCX/PPTX
- [x] **UI Low-Confidence Highlighting** — menandai baris hasil OCR dengan confidence `< 80%` untuk review cepat (`lines_meta` + Review panel)
- [x] **Audit Dataset Halaman Utuh** — benchmark memakai `naver-clova-ix/cord-v2` (10 sampel: Avg CER `17.53%`, Exact Match `1/10`, laporan di `scripts/audit_output_cord/report.md`)

---

## 3. UI & Performa Web (`local-folio.html`)

- [ ] **Turunkan CLS (`0.18` → `< 0.10`)** — kurangi *layout shift* akibat *font swap* (`Cormorant Garamond` / `Outfit`), injeksi CSS Tailwind CDN, dan reservasi ukuran ikon/banner
- [ ] **Implementasi Desain Bento UX Layout** — referensi desain sudah tersedia di `C:\AI\localfolio.figcraft` (belum diimplementasikan ke HTML)

---

## 4. Arsitektur Backend (Catatan Keputusan)

- [x] **Audit Kelayakan Rust (`PyO3`) untuk `Local-Folio`** — diputuskan **tetap di Python** karena engine berat (`ONNX Runtime`, `OpenCV`, `MuPDF`, `PDFium`, `qpdf`) sudah berjalan di C/C++. *(Opsional jangka panjang: `Tauri` hanya sebagai pengganti launcher Tkinter jika dibutuhkan).*
